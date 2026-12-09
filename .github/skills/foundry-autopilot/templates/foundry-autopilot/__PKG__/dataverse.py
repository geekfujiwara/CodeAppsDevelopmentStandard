"""Minimal Dataverse Web API client for the Foundry-hosted teammate.

Used by :mod:`skill_sync` and :mod:`test_worker` to reach the shared evaluation hub. The agent
authenticates with its own instance managed identity, so the hub records what *this* teammate
did under its own agent key - there is no service account to share.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any
from urllib.parse import quote

import httpx
from azure.identity.aio import DefaultAzureCredential, ManagedIdentityCredential

logger = logging.getLogger(__name__)

API_PATH = "/api/data/v9.2"


class Dataverse:
    def __init__(self, url: str | None = None, client_id: str | None = None) -> None:
        self._url = (url or os.getenv("DATAVERSE_URL", "")).strip().rstrip("/")
        self._client_id = client_id or os.getenv("FOUNDRY_AGENT_DEFAULT_INSTANCE_CLIENT_ID")
        self._credential = None
        self._client: httpx.AsyncClient | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._url)

    async def _headers(self) -> dict[str, str]:
        if self._credential is None:
            self._credential = (
                ManagedIdentityCredential(client_id=self._client_id)
                if self._client_id
                else DefaultAzureCredential()
            )
        token = await self._credential.get_token(f"{self._url}/.default")
        return {
            "Authorization": f"Bearer {token.token}",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        }

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=f"{self._url}{API_PATH}", timeout=60)
        return self._client

    async def get(self, query: str) -> dict[str, Any]:
        client = await self._http()
        response = await client.get(f"/{query}", headers=await self._headers())
        response.raise_for_status()
        return response.json()

    async def post(self, entity_set: str, record: dict[str, Any]) -> None:
        client = await self._http()
        response = await client.post(f"/{entity_set}", headers=await self._headers(), json=record)
        response.raise_for_status()

    async def post_created(self, entity_set: str, record: dict[str, Any]) -> str:
        client = await self._http()
        response = await client.post(f"/{entity_set}", headers=await self._headers(), json=record)
        response.raise_for_status()
        entity_uri = response.headers.get("OData-EntityId", "")
        match = re.search(r"\(([0-9a-fA-F-]{36})\)(?:\?.*)?$", entity_uri)
        if match is None:
            raise ValueError("Dataverse create did not return the created row identifier.")
        return match.group(1)

    async def delete(
        self, entity_set: str, row_id: str, *, ignore_missing: bool = False
    ) -> None:
        if re.fullmatch(r"[0-9a-fA-F-]{36}", row_id) is None:
            raise ValueError("Dataverse row identifier is invalid.")
        client = await self._http()
        response = await client.delete(
            f"/{entity_set}({row_id})", headers=await self._headers()
        )
        if ignore_missing and response.status_code == 404:
            return
        response.raise_for_status()

    async def patch(self, entity_set: str, row_id: str, record: dict[str, Any]) -> None:
        client = await self._http()
        response = await client.patch(
            f"/{entity_set}({row_id})", headers=await self._headers(), json=record
        )
        response.raise_for_status()

    async def try_patch(
        self, entity_set: str, row_id: str, record: dict[str, Any], *, etag: str | None
    ) -> bool:
        if not etag:
            raise ValueError("A Dataverse ETag is required for conditional updates.")
        headers = await self._headers()
        headers["If-Match"] = etag
        client = await self._http()
        response = await client.patch(
            f"/{entity_set}({row_id})", headers=headers, json=record
        )
        if response.status_code == 412:
            return False
        response.raise_for_status()
        return True

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._credential is not None:
            await self._credential.close()
            self._credential = None


def odata_literal(value: str) -> str:
    """Escape a string for an OData $filter literal (single quotes are doubled)."""
    return quote(value.replace("'", "''"), safe="")


def eval_agent_key() -> str:
    """This teammate's key in the evaluation hub.

    ``AGENT_*`` is reserved on Foundry hosted agents and rejected at publish, so the hosted
    container reads ``EVAL_AGENT_KEY``; ``AGENT_NAME`` still works for local runs.
    """
    return (os.getenv("EVAL_AGENT_KEY") or os.getenv("AGENT_NAME") or "").strip()
