"""Short-lived, compare-and-set meeting state shared by Activity and timer sessions."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from .schedules import Conflict, FOUNDRY_SCOPE, OP_SESSION, StateStoreRows

STATE_TYPE = "meeting_state"
RUN_EVENT = "meeting_deadline"
WAKE_TYPE = "meeting_wake"


def enabled() -> bool:
    return os.getenv("MEETING_COORDINATION_ENABLED", "").lower() == "true"


async def load_signing_key(credential) -> bytes:
    from azure.keyvault.secrets.aio import SecretClient

    url = urlsplit(os.environ["MEETING_STATE_SECRET_URI"])
    path = url.path.split("/")
    if (url.scheme != "https" or not re.fullmatch(r"[a-z0-9-]+\.vault\.azure\.net", url.netloc)
            or url.query or url.fragment or len(path) != 4 or path[1] != "secrets"
            or not re.fullmatch(r"[a-zA-Z0-9-]+", path[2])
            or not re.fullmatch(r"[0-9a-f]{32}", path[3])):
        raise ValueError("A versioned Key Vault secret URI is required for meeting state.")
    async with SecretClient(vault_url=f"https://{url.netloc}", credential=credential) as client:
        value = (await client.get_secret(path[2], path[3])).value
    try:
        key = bytes.fromhex(value or "")
    except ValueError:
        key = b""
    if len(key) != 32:
        raise ValueError("The meeting state secret must contain 32 random bytes in hexadecimal.")
    return key


def bucket_key(owner: str, chat: str) -> str:
    return hashlib.sha256(f"{owner}:{chat}".encode()).hexdigest()


def valid_deadline_url(value: str) -> bool:
    url = urlsplit(value)
    return bool(
        url.scheme == "https"
        and re.fullmatch(r"[a-z0-9.-]+\.logic\.azure\.com(?::443)?", url.netloc)
        and re.fullmatch(r"/workflows/[0-9a-f]{32}/triggers/On_approved_meeting/paths/invoke/?", url.path)
        and url.query in {"api-version=2016-06-01", "api-version=2016-10-01"}
        and not url.fragment
    )


class MeetingDeadline:
    def __init__(self, credential) -> None:
        self.credential = credential
        self.url = os.getenv("MEETING_DEADLINE_URL", "")
        if not valid_deadline_url(self.url):
            raise ValueError("A verified OAuth-only Logic Apps deadline URL is required.")

    async def register(self, row: dict) -> None:
        token = await self.credential.get_token(FOUNDRY_SCOPE)
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            response = await client.post(
                self.url, headers={"Authorization": f"Bearer {token.token}"},
                json={"key": row["key"], "token": row["run_token"], "due": row["next_run"].replace("+00:00", "Z")},
            )
        if response.status_code != 202:
            raise RuntimeError(f"The one-shot deadline did not acknowledge registration (HTTP {response.status_code}).")


def signature(key: bytes, body: dict[str, Any]) -> str:
    encoded = json.dumps(body, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
    return hmac.digest(key, encoded, "sha256").hex()


class MeetingState:
    def __init__(self, credential, key: bytes) -> None:
        self.rows = StateStoreRows(credential, name="teammate-meetings-v1", ttl=86400)
        self.key = key

    async def close(self) -> None:
        await self.rows.close()

    async def serve(self, body: dict) -> tuple[dict, int]:
        payload = body.get("payload")
        proof = body.get("proof")
        if not isinstance(payload, dict) or not isinstance(proof, str):
            return {"error": "meeting state request was not authorized"}, 403
        stamp = payload.get("stamp")
        if (type(stamp) is not int or abs(int(time.time()) - stamp) > 120
                or not hmac.compare_digest(signature(self.key, payload), proof)):
            return {"error": "meeting state request was not authorized"}, 403
        bucket = payload.get("bucket")
        if not isinstance(bucket, str) or not re.fullmatch(r"[0-9a-f]{64}", bucket):
            return {"error": "invalid meeting state key"}, 400
        if payload.get("op") == "read":
            found = await self.rows.get(bucket)
            if found is not None and not found[1]:
                raise RuntimeError("Meeting state storage did not provide a concurrency token.")
            return {"row": found}, 200
        if payload.get("op") != "save" or not isinstance(payload.get("value"), dict):
            return {"error": "unsupported meeting state operation"}, 400
        value, etag = payload["value"], payload.get("etag")
        try:
            if etag is None:
                await self.rows.create(bucket, value)
            else:
                await self.rows.put(bucket, value, etag=etag)
        except Conflict:
            return {"saved": False}, 200
        return {"saved": True}, 200


class RemoteMeetingState:
    def __init__(self, schedules, key: bytes) -> None:
        self.schedules = schedules
        self.key = key

    async def _call(self, op: str, bucket: str, **fields: Any) -> dict:
        payload = {"op": op, "bucket": bucket, "stamp": int(time.time()), **fields}
        response = await self.schedules._post(
            OP_SESSION, {"type": STATE_TYPE, "payload": payload, "proof": signature(self.key, payload)}, 40,
        )
        response.raise_for_status()
        return response.json()

    async def read(self, bucket: str) -> tuple[dict, str] | None:
        row = (await self._call("read", bucket))["row"]
        if row is not None:
            return row[0], row[1]
        return None

    async def save(self, bucket: str, value: dict, etag: str | None) -> bool:
        return (await self._call("save", bucket, value=value, etag=etag))["saved"] is True
