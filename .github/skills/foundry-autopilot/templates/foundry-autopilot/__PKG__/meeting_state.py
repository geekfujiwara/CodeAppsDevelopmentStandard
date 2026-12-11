"""Short-lived, compare-and-set meeting state shared by Activity and timer sessions."""

from __future__ import annotations

import hashlib
import math
import os
import re
from datetime import datetime
from urllib.parse import urlsplit

import httpx

from .schedules import Conflict, FOUNDRY_SCOPE, StateStoreRows

RUN_EVENT = "meeting_deadline"
WAKE_TYPE = "meeting_routine_due"
ROUTINE_TRIGGER = "deadline"
ROUTINE_ACTION = "invoke_agent_invocations_api"
ROUTINE_HEADERS = {"Foundry-Features": "Routines=V2Preview"}


def enabled() -> bool:
    return os.getenv("MEETING_COORDINATION_ENABLED", "").lower() == "true"


def bucket_key(owner: str, chat: str) -> str:
    return hashlib.sha256(f"{owner}:{chat}".encode()).hexdigest()


def routine_name(request_id: str) -> str:
    if not re.fullmatch(r"m-[0-9a-f]{12}", request_id):
        raise ValueError("Invalid meeting request ID.")
    return f"meeting-deadline-{request_id}"


def timer_epoch(row: dict) -> int:
    return math.ceil(datetime.fromisoformat(row["next_run"]).timestamp())


def is_timer_run(run: dict, due: int) -> bool:
    return (run.get("attempt_source") == "timer_delivery" and run.get("trigger_type") == "timer"
            and run.get("trigger_name") == ROUTINE_TRIGGER and run.get("action_type") == ROUTINE_ACTION
            and run.get("scheduled_fire_at") == due)


class MeetingDeadline:
    def __init__(self, credential) -> None:
        self.credential = credential
        self.endpoint = os.getenv("FOUNDRY_PROJECT_ENDPOINT", "").rstrip("/")
        self.agent = os.getenv("FOUNDRY_AGENT_NAME", "")
        url = urlsplit(self.endpoint)
        if (url.scheme != "https" or not re.fullmatch(r"[a-z0-9-]+\.services\.ai\.azure\.com", url.netloc)
                or not re.fullmatch(r"/api/projects/[A-Za-z0-9_-]+", url.path)
                or url.query or url.fragment or not self.agent):
            raise ValueError("The hosted Foundry project endpoint and agent name are required for meeting routines.")

    def _url(self, row: dict, suffix: str = "") -> str:
        return f"{self.endpoint}/routines/{routine_name(row['id'])}{suffix}?api-version=v1"

    async def _headers(self) -> dict[str, str]:
        token = await self.credential.get_token(FOUNDRY_SCOPE)
        return {"Authorization": f"Bearer {token.token}", **ROUTINE_HEADERS}

    async def register(self, row: dict) -> None:
        due = timer_epoch(row)
        name, url = routine_name(row["id"]), self._url(row)
        action = {"type": ROUTINE_ACTION, "agent_name": self.agent,
                  "input": {"type": WAKE_TYPE, "key": row["key"], "request_id": row["id"]}}
        body = {"enabled": True, "authorization": {"identity": "agent"},
                "triggers": {ROUTINE_TRIGGER: {"type": "timer", "at": due}}, "action": action}
        headers = await self._headers()
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            existing = await client.get(url, headers=headers)
            if existing.status_code != 404:
                raise RuntimeError(f"Could not reserve a new meeting routine (HTTP {existing.status_code}).")
            created = await client.put(url, headers=headers, json=body)
            if created.status_code not in {200, 201}:
                raise RuntimeError(f"Foundry did not register the meeting routine (HTTP {created.status_code}).")
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            saved = response.json()
        triggers, saved_action = saved.get("triggers") or {}, saved.get("action") or {}
        trigger = triggers.get(ROUTINE_TRIGGER) or {}
        if (saved.get("name") != name or saved.get("enabled") is not True
                or (saved.get("authorization") or {}).get("identity") != "agent"
                or set(triggers) != {ROUTINE_TRIGGER} or trigger.get("type") != "timer"
                or trigger.get("at") != due
                or any(saved_action.get(k) != v for k, v in action.items())
                or saved_action.get("agent_endpoint_id") or saved_action.get("session_id")):
            raise RuntimeError("The Foundry routine read-back did not match the approved timer.")

    async def verify_dispatch(self, row: dict) -> bool:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            response = await client.get(self._url(row, "/runs"), headers=await self._headers())
            response.raise_for_status()
            runs = response.json()["data"]
        return any(run.get("phase") == "dispatching" and is_timer_run(run, timer_epoch(row)) for run in runs)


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
