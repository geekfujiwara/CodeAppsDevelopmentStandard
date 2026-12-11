"""Short-lived, compare-and-set meeting state shared by Activity and timer sessions."""

from __future__ import annotations

import hashlib
import os
import re
from urllib.parse import urlsplit

import httpx

from .schedules import Conflict, FOUNDRY_SCOPE, StateStoreRows

RUN_EVENT = "meeting_deadline"
WAKE_TYPE = "meeting_wake"


def enabled() -> bool:
    return os.getenv("MEETING_COORDINATION_ENABLED", "").lower() == "true"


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


class MeetingState:
    def __init__(self, credential) -> None:
        if not os.environ.get("FOUNDRY_HOSTING_ENVIRONMENT"):
            raise RuntimeError("Meeting coordination requires hosted state storage, not the SDK's local store.")
        # A non-user-isolated agent store lets both the Teams turn and the timer use the same ETag.
        self.rows = StateStoreRows(credential, name="teammate-meetings-v2", ttl=86400)

    async def close(self) -> None:
        await self.rows.close()

    async def read(self, bucket: str) -> tuple[dict, str] | None:
        from azure.ai.agentserver.core.storage import FoundryStorageError

        try:
            found = await self.rows.get(bucket)
        except FoundryStorageError as error:
            raise RuntimeError(f"Meeting state read failed (HTTP {error.status_code}).") from None
        if found is not None and (not isinstance(found[1], str) or found[1] in {"", "*"}):
            raise RuntimeError("Meeting state storage did not provide a concurrency token.")
        return found

    async def save(self, bucket: str, value: dict, etag: str | None) -> bool:
        from azure.ai.agentserver.core.storage import FoundryStorageError

        try:
            if etag is None:
                await self.rows.create(bucket, value)
            else:
                await self.rows.put(bucket, value, etag=etag)
        except Conflict:
            return False
        except FoundryStorageError as error:
            raise RuntimeError(f"Meeting state write failed (HTTP {error.status_code}).") from None
        return True
