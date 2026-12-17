"""Schedules on the agent's own endpoints (feature block B11).

Invocations route (``/invocations``), reached with an Entra token:

* ``{"type": "schedule_tick"}`` from the Foundry Routine: claims due schedules and, for each,
  posts a ``schedule_run`` event to the agent's Activity route in the stored conversation.
* ``{"type": "schedule_op", ...}`` from the agent's own chat turns: create, list, delete, redeem.
  Every read and write of the store happens here because Activity sessions see a different store.

Activity route, ``schedule_run`` event: the session is bound to the teammate's instance identity,
which is what may post as the teammate (an Invocations session cannot - troubleshooting #88). The
event carries only a schedule id and a single-use token; the schedule itself comes from the store.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from aiohttp.web import Application, Request, Response, json_response
from microsoft_agents.activity import Activity, ChannelAccount

from .meeting_state import RUN_EVENT as MEETING_EVENT, WAKE_TYPE as MEETING_WAKE
from . import durable_tasks, owner_sharing
from .schedules import (
    OP_TYPE, RUN_EVENT, StateStoreRows, TICK_TYPE, handle_op, post_run_event, run_due,
    scheduled_message, stop_own_session,
)

from .mail_invocations import (
    CAPABILITY_TYPE,
    MAIL_TYPES,
    MailInvocationNotImplemented,
    capabilities,
    dispatch,
)

logger = logging.getLogger(__name__)

ROUTE = "/invocations"
# Keep the op session warm briefly for follow-up calls (create then list), then release it.
OP_IDLE_SECONDS = 60


def _payload_shape(value: Any, depth: int = 0) -> str:
    if isinstance(value, dict):
        if depth >= 2:
            return "object"
        visible = {"type", "input", "payload", "body", "data", "messages", "value"}
        fields = [
            f"{key}:{_payload_shape(item, depth + 1)}"
            for key, item in sorted(value.items())
            if key in visible
        ]
        hidden = len(value) - sum(key in visible for key in value)
        if hidden:
            fields.append(f"other:{hidden}")
        return "object{" + ",".join(fields) + "}"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


def _normalize_invocation_body(body: Any, supported_types: tuple[str, ...], depth: int = 0) -> Any:
    if depth >= 3:
        return body
    if isinstance(body, str):
        try:
            decoded = json.loads(body)
        except json.JSONDecodeError:
            return body
        return _normalize_invocation_body(decoded, supported_types, depth + 1)
    if not isinstance(body, dict):
        return body
    if body.get("type") in supported_types:
        return body
    candidates = [
        _normalize_invocation_body(body[key], supported_types, depth + 1)
        for key in ("input", "payload", "body", "data", "value")
        if key in body
    ]
    candidates = [
        candidate for candidate in candidates
        if isinstance(candidate, dict) and candidate.get("type") in supported_types
    ]
    return candidates[0] if len(candidates) == 1 else body


async def _send_routine_reply(context, reference: dict, text: str):
    activity = context.activity
    sender = activity.from_property
    # Keep the signed sender for SDK OAuth; use the stored user only to address the outgoing reply.
    activity.from_property = ChannelAccount.model_validate(reference["user"])
    try:
        return await context.send_activity(Activity(type="message", text=text, text_format="markdown"))
    finally:
        activity.from_property = sender


def register_schedule_routes(app: Application, host: Any) -> None:
    running: dict[str, asyncio.Task | None] = {"tick": None, "release": None}

    async def token(scope: str) -> str:
        return (await host.agent_instance._credential.get_token(scope)).token

    async def release_later() -> None:
        await asyncio.sleep(OP_IDLE_SECONDS)
        try:
            await stop_own_session(token)
        except Exception:
            logger.exception("Could not stop the schedule op session")

    async def tick() -> None:
        handler = getattr(host.agent_instance, "handle_schedule_tick", None)
        if handler is not None:
            try:
                await handler()
            except Exception as exc:
                logger.error("Evaluation Agent tick failed: %s", type(exc).__name__)
            finally:
                try:
                    await stop_own_session(token)
                except Exception:
                    logger.exception("Could not stop the tick session")
            return
        try:
            await run_due(host.agent_instance.schedule_book, lambda s: post_run_event(s, token))
        except Exception:
            logger.exception("Schedule tick failed")
        ledger = getattr(host.agent_instance, "task_ledger", None)
        if ledger is not None:
            try:
                await durable_tasks.dispatch_due(
                    ledger, lambda task: post_run_event(task, token, event=durable_tasks.RUN_EVENT),
                )
            except (OSError, RuntimeError, ValueError):
                logger.exception("Durable task tick failed")
        try:
            # Stopping the session kills hub workers mid-job, leaving rows stuck in "running".
            for worker_name in ("_test_worker",):
                worker = getattr(host.agent_instance, worker_name, None)
                if worker is not None:
                    await worker.drain_all()
        except Exception:
            logger.exception("Evaluation drain failed")
        finally:
            try:
                await stop_own_session(token)
            except Exception:
                logger.exception("Could not stop the tick session")

    async def invocations(request: Request) -> Response:
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            logger.warning("Rejected Foundry Invocations payload error=invalid_json")
            return json_response({"error": "invalid JSON invocation"}, status=400)
        received_body = body
        from . import generated_documents

        supported_types = (TICK_TYPE, OP_TYPE, MEETING_WAKE, durable_tasks.OP_TYPE,
                           owner_sharing.OP_TYPE, generated_documents.OP_TYPE, CAPABILITY_TYPE, *MAIL_TYPES)
        body = _normalize_invocation_body(body, supported_types)
        kind = body.get("type") if isinstance(body, dict) else None
        if kind not in supported_types:
            logger.warning(
                "Rejected Foundry Invocations payload shape=%s",
                _payload_shape(received_body),
            )
            return json_response({"error": "unsupported type"}, status=400)
        agent = host.agent_instance
        if agent is None:
            return json_response({"error": "agent is not initialized"}, status=409)
        if kind in {owner_sharing.OP_TYPE, generated_documents.OP_TYPE}:
            if getattr(agent, "_credential", None) is None:
                return json_response({"error": "agent is not initialized"}, status=409)
            rows = (StateStoreRows(agent._credential, name=generated_documents.STORE)
                    if kind == generated_documents.OP_TYPE else
                    StateStoreRows(agent._credential, name=owner_sharing.STORE, ttl=7 * 86400))
            try:
                result, status = await owner_sharing.handle_op(rows, body)
            finally:
                await rows.close()
            if running["release"] is not None:
                running["release"].cancel()
            running["release"] = asyncio.create_task(release_later())
            return json_response(result, status=status)
        if kind == durable_tasks.OP_TYPE:
            ledger = getattr(agent, "task_ledger", None)
            if ledger is None:
                return json_response({"error": "durable tasks are not enabled"}, status=409)
            result, status = await durable_tasks.handle_op(ledger, body)
            if running["release"] is not None:
                running["release"].cancel()
            running["release"] = asyncio.create_task(release_later())
            return json_response(result, status=status)
        if kind == MEETING_WAKE:
            if set(body) != {"type", "key", "request_id"} or not all(
                isinstance(body[field], str) for field in ("key", "request_id")
            ):
                return json_response({"error": "invalid meeting routine input"}, status=400)
            coordinator = getattr(agent, "meeting_coordinator", None)
            if coordinator is None:
                return json_response({"error": "meeting coordination is not enabled"}, status=409)
            if running["release"] is not None:
                running["release"].cancel()
                running["release"] = None
            from .meeting_coordinator import FAILURES, audit

            row = None
            try:
                row = await coordinator.pending_routine(body["key"], body["request_id"])
                if row is None:
                    return json_response({"error": "deadline is not redeemable"}, status=409)
                if not await coordinator.deadline.verify_dispatch(row):
                    audit(row, "foundry-routine-unverified", "timer-dispatch-not-visible")
                    return json_response({"error": "Foundry timer dispatch is not verified"}, status=503)
                audit(row, "foundry-routine-delivered")
                await post_run_event({**row, "id": row["key"]}, token, event=MEETING_EVENT)
            except FAILURES as error:
                if row is not None:
                    audit(row, "deadline-dispatch-failed", type(error).__name__)
                else:
                    logger.error("Meeting deadline state could not be read: %s", type(error).__name__)
                return json_response({"error": "deadline dispatch could not be verified"}, status=502)
            finally:
                running["release"] = asyncio.create_task(release_later())
            return json_response({"status": "dispatched"}, status=200)
        if kind == CAPABILITY_TYPE:
            return json_response(
                capabilities(getattr(agent, "mail_invocation_handler", None))
            )
        if kind in MAIL_TYPES:
            try:
                result = await dispatch(
                    getattr(agent, "mail_invocation_handler", None),
                    kind,
                    body,
                )
            except MailInvocationNotImplemented as error:
                return json_response({"error": str(error)}, status=501)
            except (TypeError, ValueError) as error:
                logger.exception("Mail invocation rejected")
                return json_response(
                    {"error": type(error).__name__, "message": str(error)},
                    status=422,
                )
            return json_response(result)
        if kind == OP_TYPE and getattr(agent, "schedule_book", None) is None:
            return json_response({"error": "schedules are not enabled"}, status=409)
        if (
            kind == TICK_TYPE
            and getattr(agent, "handle_schedule_tick", None) is None
            and getattr(agent, "schedule_book", None) is None
        ):
            return json_response({"error": "schedule ticks are not enabled"}, status=409)
        if kind == OP_TYPE:
            result, status = await handle_op(agent.schedule_book, body)
            if running["release"] is not None:
                running["release"].cancel()
            running["release"] = asyncio.create_task(release_later())
            return json_response(result, status=status)
        current = running["tick"]
        if current is not None and not current.done():
            return json_response({"status": "busy"}, status=202)
        # Acknowledge promptly; the tick can outlive the invoking HTTP request.
        running["tick"] = asyncio.create_task(tick())
        return json_response({"status": "accepted"}, status=202)

    async def on_run_event(context, _state) -> None:
        activity = context.activity
        if getattr(activity, "name", "") == durable_tasks.RUN_EVENT:
            agent = host.agent_instance
            client = getattr(agent, "task_client", None)
            if client is None:
                logger.error("Durable task event received without a canonical client")
                return
            value = activity.value if isinstance(activity.value, dict) else {}
            task = await client.call(
                "redeem", task_id=str(value.get("schedule_id") or ""),
                token=str(value.get("run_token") or ""),
                conversation_id=str(getattr(activity.conversation, "id", "") or ""),
            )
            if task is None:
                logger.warning("Durable task event could not be redeemed")
                return
            activity.local_timezone = task["timezone"]
            message = "預かっている仕事を再開し、今回確認できた結果と次の一手を元の依頼者へ伝えてください。"
            activity.text = message
            reply = await agent.process_user_message(
                message, host.agent_app.auth, host.auth_handler_name, context,
                entrusted_task=task, redeemed_routine=True,
            )
            if task.get("outreach"):
                state = await client.call("outreach_snapshot", owner_id=task["owner_id"], task_id=task["id"])
                notified = bool(state["outreach"]["notice"] and state["status"] in durable_tasks.ACTIVE)
                if notified:
                    if not state["progress"].strip():
                        raise RuntimeError("The verified delegated task status report was empty.")
                    sent = await _send_routine_reply(context, task["reference"], state["progress"])
                    if not getattr(sent, "id", None):
                        raise RuntimeError("The delegated task status report was not confirmed.")
                await client.call("delivered", owner_id=task["owner_id"], task_id=task["id"], notified=notified)
                return
            state = await client.call("outreach_snapshot", owner_id=task["owner_id"], task_id=task["id"])
            changed = any(state.get(field) != task.get(field) for field in ("status", "progress", "waiting_for"))
            notified = bool(reply.strip() and state["status"] in durable_tasks.ACTIVE
                            and (changed or not task.get("last_delivered")))
            if notified:
                await _send_routine_reply(context, task["reference"], reply)
            await client.call("delivered", owner_id=task["owner_id"], task_id=task["id"], notified=notified)
            return
        if getattr(activity, "name", "") == MEETING_EVENT:
            agent = host.agent_instance
            if agent is not None and getattr(agent, "meeting_coordinator", None) is not None:
                await agent.on_meeting_deadline(context, host.agent_app.auth, host.auth_handler_name)
            return
        if getattr(activity, "name", "") != RUN_EVENT:
            return
        agent = host.agent_instance
        if agent is None or getattr(agent, "schedule_client", None) is None:
            return
        value = activity.value if isinstance(activity.value, dict) else {}
        schedule = await agent.schedule_client.redeem(
            str(value.get("schedule_id") or ""), str(value.get("run_token") or "")
        )
        conversation = (schedule or {}).get("reference", {}).get("conversation") or {}
        if not schedule or conversation.get("id") != getattr(activity.conversation, "id", None):
            logger.warning("Ignored a schedule_run event that did not redeem")
            return
        message = scheduled_message(schedule)
        activity.text = message
        activity.local_timezone = schedule["timezone"]
        logger.info("Running schedule %s", schedule["id"])
        reply = await agent.process_user_message(
            message, host.agent_app.auth, host.auth_handler_name, context, redeemed_routine=True,
            routine_schedule=schedule,
        )
        await _send_routine_reply(context, schedule["reference"], reply)

    handler_config = {"auth_handlers": [host.auth_handler_name]} if host.auth_handler_name else {}
    host.agent_app.activity("event", **handler_config)(on_run_event)
    app.router.add_post(ROUTE, invocations)
