"""Requester-bound work ledger in the canonical Invocations state store."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from copilot import Tool, define_tool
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
            "timezone": zone, "status": "in_progress", "progress": "", "waiting_for": "",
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

    async def clarification_sources(
        self, *, participant: str, chat: str, agent: str, tenant: str, received_at: datetime,
    ) -> list[dict]:
        from .meeting_graph import moment

        candidates = []
        for row, _ in await self.rows.query():
            outreach = row.get("outreach") or {}
            if (row["status"] not in ACTIVE or outreach.get("participant") != participant
                    or outreach.get("chat") != chat or (outreach.get("agent"), outreach.get("tenant")) != (agent, tenant)
                    or outreach.get("state") not in {"waiting", "awaiting_result", "awaiting_clarification"}):
                continue
            reference = row["reference"]
            return_chat = reference["conversation"]["id"]
            sent_at = outreach.get("first_sent_at") or outreach.get("sent_at")
            anchor = outreach.get("message_id")
            if (reference["user"].get("aadObjectId") != row["owner_id"] or outreach.get("requester_chat") != return_chat
                    or not isinstance(sent_at, str) or not anchor or received_at < moment(sent_at)):
                raise ValueError("The original assignment's sender, conversation or posting evidence is incomplete.")
            candidates.append({"requester": row["owner_id"], "return_chat": return_chat,
                               "anchors": tuple(outreach.get("message_ids") or [anchor]), "topic": outreach["instruction"]})
        return candidates

    async def update(self, owner_id: str, task_id: str, *, status: str, progress: str,
                     waiting_for: str, now: datetime | None = None) -> dict:
        if status not in STATUSES or len(progress) > 4000 or len(waiting_for) > 1000:
            raise ValueError("Invalid task status or progress.")
        found = await self.rows.get(task_id)
        if found is None or found[0]["owner_id"] != owner_id:
            raise ValueError("No task with that ID belongs to this requester.")
        row, etag = found
        if row.get("outreach") and row["status"] not in ACTIVE and status in ACTIVE:
            raise ValueError("A closed delegated task cannot be reopened as an automatic send.")
        if status == "completed" and row.get("outreach") and row["status"] != "completed":
            raise ValueError("A delegated task closes only after a verified completion report is delivered.")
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

    async def outreach_snapshot(self, owner_id: str, task_id: str) -> dict:
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id:
            raise ValueError("No task with that ID belongs to this requester.")
        row, etag = found
        return {**view(row), "source_id": row["source_id"], "outreach": row.get("outreach"), "revision": etag}

    async def record_routine_progress(self, owner_id: str, task_id: str, reserved_at: str, *,
                                      status: str, progress: str, waiting_for: str) -> dict:
        if status not in {"waiting", "in_progress"} or not progress.strip() or len(progress) > 4000 or len(waiting_for) > 1000:
            raise ValueError("A Routine can save only bounded progress or waiting state.")
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id:
            raise ValueError("No matching task belongs to the requester.")
        row, etag = found
        if (row["status"] not in ACTIVE or row.get("outreach") or row["delivery_state"] != "delivering"
                or not reserved_at or row["reserved_at"] != reserved_at):
            raise ValueError("Progress needs the active redeemed follow-up, not a closed or unrelated task.")
        changes = {"status": status, "progress": progress.strip(), "waiting_for": waiting_for.strip()}
        if all(row.get(key) == value for key, value in changes.items()):
            return view(row)
        await self.rows.put(task_id, {**row, **changes, "updated_at": _utc(datetime.now(timezone.utc))}, etag)
        saved = await self.rows.get(task_id)
        if not saved or any(saved[0].get(key) != value for key, value in changes.items()):
            raise RuntimeError("The Routine progress could not be read back.")
        return view(saved[0])

    async def record_outreach(self, owner_id: str, task_id: str, revision: str,
                              outreach: dict, progress: str, waiting_for: str) -> dict:
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id or found[0]["status"] not in ACTIVE:
            raise ValueError("No active task with that ID belongs to this requester.")
        row, etag = found
        if not revision or revision != etag:
            raise Conflict(task_id)
        previous = row.get("outreach")
        if outreach.get("requester_chat") != row["reference"]["conversation"]["id"]:
            raise ValueError("The delegated task did not bind to its original conversation.")
        if previous is None and outreach.get("state") != "prepared":
            raise ValueError("A delegated task must record its approved scope before sending.")
        if previous and (any(previous[field] != outreach.get(field)
                             for field in ("agent", "tenant", "recipient", "instruction"))
                         or any(previous.get(field, "") != outreach.get(field, "")
                                for field in ("result_to_deliver", "replaces_task_id"))
                         or any(previous.get(field) and previous[field] != outreach.get(field)
                                for field in ("participant", "chat"))):
            raise ValueError("The scope of a delegated task cannot be changed in a follow-up.")
        if outreach.get("state") == "reported_complete" and not (
            outreach.get("reply_id") and outreach.get("notice") is True
            and (not outreach.get("result_to_deliver") or outreach.get("verified_result"))
        ):
            raise ValueError("A verified reply and a pending owner report are required for completion.")
        await self.rows.put(task_id, {
            **row, "outreach": outreach, "status": "waiting", "progress": progress,
            "waiting_for": waiting_for, "updated_at": _utc(datetime.now(timezone.utc)),
        }, etag)
        saved = await self.outreach_snapshot(owner_id, task_id)
        if saved["outreach"] != outreach or saved["status"] != "waiting":
            raise RuntimeError("The delegated task state could not be verified.")
        return saved

    async def delivered(self, owner_id: str, task_id: str, now: datetime | None = None, *,
                        notified: bool = True) -> None:
        found = await self.rows.get(task_id)
        if not found or found[0]["owner_id"] != owner_id:
            raise ValueError("Cannot complete delivery for another requester.")
        row, etag = found
        if row["delivery_state"] != "delivering":
            raise ValueError("Task delivery was not reserved.")
        now = now or datetime.now(timezone.utc)
        outreach = row.get("outreach")
        if outreach and outreach["notice"] and row["status"] in ACTIVE:
            if not notified:
                raise ValueError("A pending status report has not been delivered.")
            row = {**row, "outreach": {**outreach, "notice": False}}
            if outreach["state"] == "reported_complete" and row["status"] in ACTIVE:
                row.update(status="completed", waiting_for="", updated_at=_utc(now))
        paused = bool(outreach and outreach["state"] == "paused")
        wait = timedelta(days=1) if paused else timedelta(hours=1)
        next_run = (
            business_due(now + wait, row["timezone"]) if row["status"] in ACTIVE and (
                not paused or outreach.get("pause_reason") == "limit"
            ) else None
        )
        await self.rows.put(task_id, {
            **row, "delivery_state": "ready", "next_run": next_run,
            **({"last_delivered": _utc(now)} if notified else {}),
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
                "outreach_snapshot": ledger.outreach_snapshot, "record_outreach": ledger.record_outreach,
                "record_routine_progress": ledger.record_routine_progress,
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


class RoutineProgress(BaseModel):
    status: Literal["in_progress", "waiting"]
    progress: str = Field(min_length=1, max_length=4000, description="What was actually verified or advanced in this run.")
    waiting_for: str = Field(default="", max_length=1000, description="Remaining dependency and the next step.")


def build_routine_progress_tool(client: RemoteTasks, task: dict) -> Tool:
    async def record(params: RoutineProgress, _invocation: Any) -> str:
        result = await client.call(
            "record_routine_progress", owner_id=task["owner_id"], task_id=task["id"],
            reserved_at=task["reserved_at"], **params.model_dump(),
        )
        return json.dumps(result, ensure_ascii=False)

    return define_tool(
        "record_entrusted_progress", handler=record, params_type=RoutineProgress,
        description="Record newly verified progress or a blocker only for the redeemed task. "
        "This does not send anything, expand approval, or mark the task complete.",
    )


def build_task_tools(client: RemoteTasks, *, owner_id: str, owner_name: str, source_id: str,
                     reference: dict, zone: str, followup_id: str = "") -> list:
    async def accept(params: AcceptTask, _invocation: Any) -> str:
        result = await client.call(
            "accept", owner_id=owner_id, owner_name=owner_name, goal=params.goal,
            source_id=source_id, reference=reference, zone=zone,
        )
        return json.dumps(result, ensure_ascii=False)

    async def update(params: UpdateTask, _invocation: Any) -> str:
        from .semantic_intent import authorize_write, current_context, intent_scope

        if followup_id and params.task_id != followup_id:
            raise ValueError("A follow-up can update only its redeemed task.")
        context = current_context()
        if context is None:
            raise ValueError("A task change requires the authenticated request's SDK authorization.")
        target = await client.call("outreach_snapshot", owner_id=owner_id, task_id=params.task_id)
        with intent_scope(replace(context, state=(*context.state, view(target)))):
            if not await authorize_write("update_entrusted_task", params.model_dump()):
                raise ValueError("The verified request does not authorize this task change.")
        result = await client.call("update", owner_id=owner_id, **params.model_dump())
        return json.dumps(result, ensure_ascii=False)

    async def list_all(_params: ListTasks, _invocation: Any) -> str:
        return json.dumps(await client.call("list_for", owner_id=owner_id), ensure_ascii=False)

    tools = [define_tool(
        "update_entrusted_task", description="Persist progress/waiting/result/cancellation on a task owned by this requester. "
        "After any work attempt, update the task before replying. Set waiting with the exact missing input, access, "
        "or person when blocked; do not leave attempted work queued. Set completed only after the requested result "
        "is verified and reported to the original requester.",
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
