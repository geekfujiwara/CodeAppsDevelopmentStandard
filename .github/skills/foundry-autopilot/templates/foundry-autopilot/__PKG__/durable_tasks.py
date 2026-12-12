"""Requester-bound work ledger in the canonical Invocations state store."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from copilot import define_tool
from pydantic import BaseModel, Field

from .schedules import Conflict, RemoteSchedules, StateStoreRows, _utc

logger = logging.getLogger(__name__)
OP_TYPE = "durable_task_op"
RUN_EVENT = "durable_task_followup"
ACTIVE = {"queued", "in_progress", "waiting"}
STATUSES = ACTIVE | {"completed", "cancelled"}


def business_due(after: datetime, zone: str) -> str:
    local = after.astimezone(ZoneInfo(zone))
    for _ in range(8):
        if local.weekday() < 5 and 9 <= local.hour < 18:
            return _utc(local)
        if local.weekday() < 5 and local.hour < 9:
            return _utc(local.replace(hour=9, minute=0, second=0, microsecond=0))
        local = (local + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    raise ValueError("No business follow-up time could be computed.")


def view(row: dict) -> dict:
    return {key: row.get(key) for key in (
        "id", "owner_name", "goal", "status", "progress", "waiting_for",
        "next_run", "updated_at", "delivery_state",
    )}


class TaskLedger:
    def __init__(self, rows: Any) -> None:
        self.rows = rows

    @classmethod
    def from_credential(cls, credential: Any) -> TaskLedger:
        return cls(StateStoreRows(credential, name="teammate-durable-tasks"))

    async def close(self) -> None:
        await self.rows.close()

    async def accept(self, *, owner_id: str, owner_name: str, goal: str, source_id: str,
                     reference: dict, zone: str, now: datetime | None = None) -> dict:
        uuid.UUID(owner_id)
        user = reference.get("user") or {}
        conversation = reference.get("conversation") or {}
        if (user.get("aadObjectId") != owner_id or not conversation.get("id")
                or conversation.get("conversationType", "").casefold() not in {"personal", "oneonone"}
                or not source_id or not goal.strip() or len(goal) > 4000):
            raise ValueError("A task needs a verified private requester, source message and bounded goal.")
        ZoneInfo(zone)
        key = hashlib.sha256(f"{owner_id}|{conversation['id']}|{source_id}".encode()).hexdigest()
        found = await self.rows.get(key)
        if found:
            return view(found[0])
        now = now or datetime.now(timezone.utc)
        row = {
            "id": key, "owner_id": owner_id, "owner_name": owner_name,
            "goal": goal.strip(), "source_id": source_id, "reference": reference,
            "timezone": zone, "status": "queued", "progress": "", "waiting_for": "",
            "created_at": _utc(now), "updated_at": _utc(now),
            "next_run": business_due(now + timedelta(hours=1), zone),
            "delivery_state": "ready", "run_token": "", "reserved_at": "",
        }
        try:
            await self.rows.create(key, row)
        except Conflict:
            found = await self.rows.get(key)
            if found is None:
                raise
            return view(found[0])
        saved = await self.rows.get(key)
        if saved is None or saved[0]["goal"] != row["goal"]:
            raise RuntimeError("The accepted task could not be read back.")
        logger.info("Durable task accepted id=%s", key)
        return view(saved[0])

    async def list_for(self, owner_id: str) -> list[dict]:
        uuid.UUID(owner_id)
        return [view(row) for row, _ in await self.rows.query(owner_id=owner_id)]

    async def update(self, owner_id: str, task_id: str, *, status: str, progress: str,
                     waiting_for: str, now: datetime | None = None) -> dict:
        if status not in STATUSES or len(progress) > 4000 or len(waiting_for) > 1000:
            raise ValueError("Invalid task status or progress.")
        found = await self.rows.get(task_id)
        if found is None or found[0]["owner_id"] != owner_id:
            raise ValueError("No task with that ID belongs to this requester.")
        row, etag = found
        now = now or datetime.now(timezone.utc)
        row = {**row, "status": status, "progress": progress, "waiting_for": waiting_for,
               "updated_at": _utc(now)}
        if status not in ACTIVE:
            row.update(next_run=None, run_token="")
        elif not row.get("next_run"):
            row["next_run"] = business_due(now + timedelta(hours=1), row["timezone"])
        await self.rows.put(task_id, row, etag)
        return view(row)

    async def claim_due(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now(timezone.utc)
        claimed = []
        for row, etag in await self.rows.query(due_before=_utc(now)):
            if row["status"] not in ACTIVE or row["delivery_state"] != "ready":
                continue
            if business_due(now, row["timezone"]) != _utc(now):
                continue
            item = {**row, "delivery_state": "reserved", "run_token": secrets.token_urlsafe(32),
                    "reserved_at": _utc(now)}
            try:
                await self.rows.put(row["id"], item, etag)
            except Conflict:
                continue
            claimed.append(item)
        return claimed

    async def redeem(self, task_id: str, token: str, conversation_id: str) -> dict | None:
        found = await self.rows.get(task_id)
        if not found:
            return None
        row, etag = found
        if (row["status"] not in ACTIVE or row["delivery_state"] != "reserved"
                or not token or not hmac.compare_digest(row.get("run_token", ""), token)
                or row["reference"]["conversation"]["id"] != conversation_id
                or datetime.now(timezone.utc) - datetime.fromisoformat(row["reserved_at"]) > timedelta(minutes=15)):
            return None
        row = {**row, "delivery_state": "delivering", "run_token": ""}
        try:
            await self.rows.put(task_id, row, etag)
        except Conflict:
            return None
        return row

    async def delivered(self, owner_id: str, task_id: str, now: datetime | None = None) -> None:
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id:
            raise ValueError("Cannot complete delivery for another requester.")
        row, etag = found
        if row["delivery_state"] != "delivering":
            raise ValueError("Task delivery was not reserved.")
        now = now or datetime.now(timezone.utc)
        await self.rows.put(task_id, {
            **row, "delivery_state": "ready", "last_delivered": _utc(now),
            "next_run": business_due(now + timedelta(hours=1), row["timezone"]) if row["status"] in ACTIVE else None,
        }, etag)

    async def reserve_ack(self, owner_id: str, task_id: str) -> bool:
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id:
            raise ValueError("No matching task to acknowledge.")
        row, etag = found
        if row.get("ack_state"):
            return False
        try:
            await self.rows.put(task_id, {**row, "ack_state": "reserved"}, etag)
        except Conflict:
            return False
        return True

    async def finish_ack(self, owner_id: str, task_id: str) -> None:
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id or found[0].get("ack_state") != "reserved":
            raise ValueError("No reserved acknowledgement.")
        row, etag = found
        await self.rows.put(task_id, {**row, "ack_state": "sent", "acknowledged_at": _utc(datetime.now(timezone.utc))}, etag)


async def handle_op(ledger: TaskLedger, body: dict) -> tuple[dict, int]:
    args = body.get("args")
    if not isinstance(args, dict):
        return {"error": "task arguments must be an object"}, 400
    handlers = {"accept": ledger.accept, "list_for": ledger.list_for, "update": ledger.update,
                "redeem": ledger.redeem, "delivered": ledger.delivered,
                "reserve_ack": ledger.reserve_ack, "finish_ack": ledger.finish_ack}
    handler = handlers.get(body.get("op"))
    if handler is None:
        return {"error": "unknown task operation"}, 400
    try:
        return {"result": await handler(**args)}, 200
    except (ValueError, TypeError, Conflict) as error:
        logger.warning("Durable task operation rejected op=%s error=%s", body.get("op"), type(error).__name__)
        return {"error": str(error), "error_kind": "task"}, 409


class RemoteTasks(RemoteSchedules):
    async def call(self, op: str, **args: Any) -> Any:
        response = await self._post("durable-task-admin", {"type": OP_TYPE, "op": op, "args": args}, 90)
        if response.status_code >= 400:
            raise RuntimeError(f"Task {op} failed with HTTP {response.status_code}; no success confirmed.")
        body = response.json()
        if "result" not in body:
            raise RuntimeError("Task operation returned an unrecognised response.")
        return body["result"]


class AcceptTask(BaseModel):
    goal: str = Field(min_length=1, max_length=4000, description="The explicitly requested goal; do not broaden its approval.")


class UpdateTask(BaseModel):
    task_id: str
    status: Literal["queued", "in_progress", "waiting", "completed", "cancelled"]
    progress: str = Field(max_length=4000, description="Evidence-based progress or result for the requester.")
    waiting_for: str = Field(default="", max_length=1000, description="Who/what is awaited and the exact answer needed.")


class ListTasks(BaseModel):
    pass


def build_task_tools(client: RemoteTasks, *, owner_id: str, owner_name: str, source_id: str,
                     reference: dict, zone: str, followup_id: str = "") -> list:
    async def accept(params: AcceptTask, _invocation: Any) -> str:
        result = await client.call(
            "accept", owner_id=owner_id, owner_name=owner_name, goal=params.goal,
            source_id=source_id, reference=reference, zone=zone,
        )
        return json.dumps(result, ensure_ascii=False)

    async def update(params: UpdateTask, _invocation: Any) -> str:
        if followup_id and params.task_id != followup_id:
            raise ValueError("A follow-up can update only its redeemed task.")
        result = await client.call("update", owner_id=owner_id, **params.model_dump())
        return json.dumps(result, ensure_ascii=False)

    async def list_all(_params: ListTasks, _invocation: Any) -> str:
        return json.dumps(await client.call("list_for", owner_id=owner_id), ensure_ascii=False)

    tools = [define_tool(
        "update_entrusted_task", description="Persist progress/waiting/result/cancellation on a task owned by this requester. "
        "A completed task must have verified results reported to the original requester.",
        handler=update, params_type=UpdateTask, skip_permission=True,
    )]
    if not followup_id:
        tools.extend([
            define_tool("accept_entrusted_task", description="Persist an actionable request BEFORE working on it or contacting others. "
                        "A read-back result is required before saying it is queued. One task per source message; keep composite goals together.",
                        handler=accept, params_type=AcceptTask, skip_permission=True),
            define_tool("list_entrusted_tasks", description="Recall this verified requester's persistent tasks, including goals and waiting parties.",
                        handler=list_all, params_type=ListTasks, skip_permission=True),
        ])
    return tools


async def dispatch_due(ledger: TaskLedger, send) -> None:
    for task in await ledger.claim_due():
        try:
            await send(task)
            logger.info("Durable task follow-up handed over id=%s", task["id"])
        except (httpx.HTTPError, OSError, RuntimeError, ValueError):
            # Unknown delivery is left reserved, never replayed by the next timer.
            logger.exception("Durable task follow-up unconfirmed id=%s; reconciliation required", task["id"])
