"""Approved calendar writes using the hired agent's delegated Work IQ."""

from __future__ import annotations

import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode

import httpx2
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import AwareDatetime, BaseModel, Field

from .calendar_availability import WORK_IQ_ENDPOINT, WORK_IQ_SCOPE

logger = logging.getLogger(__name__)
CREATE_TOOL = "create_calendar_event"
CANCEL_TOOL = "cancel_calendar_event"
_CREATE_MARKER = re.compile(r"\baccept-[0-9a-f]{32}-meeting-create\b")
_CANCEL_MARKER = re.compile(r"\baccept-[0-9a-f]{32}-meeting-cancel\b")


class CreateEventParams(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    start: AwareDatetime
    end: AwareDatetime
    attendee: str = "requester"


class CancelEventParams(BaseModel):
    subject: str = Field(min_length=1, max_length=200)


class CalendarWriteBlocked(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def calendar_write_recovery_tool(tool_name: str, arguments: Any) -> str | None:
    name = (tool_name or "").casefold()
    args = arguments if isinstance(arguments, dict) else {}
    parent = str(args.get("parentUrl") or "").casefold()
    entity = str(args.get("entityUrl") or "").casefold()
    if "workiq" not in name:
        return None
    if name.endswith("create-entity") or name.endswith("create_entity"):
        return CREATE_TOOL if parent == "/me/events" else None
    if name.endswith("delete-entity") or name.endswith("delete_entity"):
        return CANCEL_TOOL if entity.startswith("/me/events/") else None
    return None


def graph_utc(value: AwareDatetime) -> dict[str, str]:
    return {
        "dateTime": value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(),
        "timeZone": "UTC",
    }


def event_dates(start: AwareDatetime, end: AwareDatetime) -> tuple[dict[str, str], dict[str, str]]:
    duration = end - start
    if not timedelta(minutes=5) <= duration <= timedelta(hours=8):
        raise ValueError("Calendar event duration must be between 5 minutes and 8 hours.")
    return graph_utc(start), graph_utc(end)


def same_graph_time(value: Any, expected: AwareDatetime) -> bool:
    if not isinstance(value, str):
        return False
    try:
        actual = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if actual.tzinfo is None:
        actual = actual.replace(tzinfo=timezone.utc)
    return actual.astimezone(timezone.utc) == expected.astimezone(timezone.utc)


def calendar_address(alias: str, requester: str, teammate: str, domains: set[str]) -> str:
    value = alias.strip().lower()
    aliases = {
        "requester": requester.strip().lower(),
        "owner": requester.strip().lower(),
        "teammate": teammate.strip().lower(),
        "agent": teammate.strip().lower(),
    }
    address = aliases.get(value, value)
    if (
        re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", address) is None
        or address.rpartition("@")[2] not in domains
    ):
        raise ValueError("Calendar writes require exactly one configured internal attendee.")
    return address


@asynccontextmanager
async def verified_work_iq_session(token: str, agent: str, *, timeout: float = 60.0):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx2.Timeout(timeout, connect=15.0),
        follow_redirects=False,
    ) as http_client:
        async with streamable_http_client(
            WORK_IQ_ENDPOINT, http_client=http_client, terminate_on_close=False
        ) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                identity = await session.call_tool("fetch", {"entityUrls": ["/me?$select=id"]})
                identity_payload = identity.structured_content or {}
                rows = identity_payload.get("results") if isinstance(identity_payload, dict) else None
                verified = (
                    not identity.is_error and isinstance(rows, list) and len(rows) == 1
                    and isinstance(rows[0], dict) and rows[0].get("statusCode") == 200
                    and isinstance(rows[0].get("data"), dict) and rows[0]["data"].get("id") == agent
                )
                if not verified:
                    raise CalendarWriteBlocked("workiq-agent-identity", "Work IQ did not verify the hired agent identity.")
                yield session


async def work_iq_payload(
    token: str, agent: str, tool: str, arguments: dict[str, Any],
) -> dict[str, Any]:
    async with verified_work_iq_session(token, agent) as session:
        result = await session.call_tool(tool, arguments)
    payload = result.structured_content
    status = payload.get("statusCode") if isinstance(payload, dict) else None
    if type(status) is int and status >= 400:
        raise CalendarWriteBlocked(f"workiq-http-{status}", "Work IQ reported a downstream failure.")
    if result.is_error:
        denied = any(
            getattr(item, "text", "").strip().casefold() in {
                "path is not in the policy allowlist.", "access denied by workiq policy.",
            }
            for item in result.content
        )
        raise CalendarWriteBlocked(
            "workiq-policy-denied" if denied else "workiq-tool-error",
            "Work IQ rejected the operation or returned an unverified outcome.",
        )
    if not isinstance(payload, dict):
        raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ returned no structured result.")
    return payload


async def work_iq_find_event(token: str, agent: str, subject: str) -> str:
    escaped = subject.replace("'", "''")
    query = urlencode({"$filter": f"subject eq '{escaped}'", "$select": "id,subject,isOrganizer"})
    payload = await work_iq_payload(
        token, agent, "fetch", {"entityUrls": [f"/me/events?{query}"]},
    )
    rows = payload.get("results")
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or rows[0].get("statusCode") != 200):
        raise CalendarWriteBlocked("workiq-event-unresolved", "Work IQ did not resolve one exact event.")
    data = rows[0].get("data")
    events = data.get("value") if isinstance(data, dict) and not data.get("@odata.nextLink") else None
    if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
        raise CalendarWriteBlocked("workiq-event-unresolved", "Work IQ did not resolve one exact event.")
    matches = [item for item in events if item.get("subject") == subject]
    event_id = matches[0].get("id") if len(matches) == 1 else None
    if (not isinstance(event_id, str) or not event_id.strip() or event_id in {".", ".."}
            or matches[0].get("isOrganizer") is not True):
        raise CalendarWriteBlocked("workiq-event-unresolved", "Work IQ did not resolve one event organized by the agent.")
    return event_id


def calendar_error_code(error: BaseException) -> str:
    if isinstance(error, BaseExceptionGroup):
        if error.subgroup(lambda item: not isinstance(
            item, (BaseExceptionGroup, ClientAuthenticationError, MCPError, httpx2.HTTPError,
                   TimeoutError, ValueError)
        )):
            raise error
        codes = [calendar_error_code(item) for item in error.exceptions]
        return next((code for code in codes if code != "workiq-transport"), "workiq-transport")
    if isinstance(error, ClientAuthenticationError):
        return "workiq-consent"
    if isinstance(error, CalendarWriteBlocked):
        return error.code
    if isinstance(error, (httpx2.HTTPError, MCPError, TimeoutError)):
        return "workiq-transport"
    return "workiq-invalid-result"


def build_calendar_write_tools(
    *, activity, graph_token, owner: str, agent: str, internal_domains: str, version: str,
    owner_address: str, agent_address: str,
) -> list[Tool]:
    chat_id = getattr(activity.conversation, "id", None)
    requester = getattr(activity.from_property, "aad_object_id", None)
    question = (activity.text or "").strip()
    if not (
        activity.type == "message"
        and str(activity.channel_id).startswith("msteams")
        and requester
        and requester == owner
        and chat_id
        and activity.id
        and question
    ):
        return []
    domains = {item.strip().lower() for item in internal_domains.split(",") if item.strip()}
    attempted: set[tuple[str, str]] = set()

    def claim(operation: str, target: str) -> None:
        key = (operation, target)
        if key in attempted:
            raise CalendarWriteBlocked("calendar-write-already-attempted",
                                       "The same Work IQ write was already attempted this turn.")
        attempted.add(key)

    def evidence(operation: str, outcome: str) -> None:
        marker = (_CREATE_MARKER if operation == "create" else _CANCEL_MARKER).search(question)
        if marker and version.isdecimal():
            logger.info(
                "Calendar write evidence: %s version=%s operation=%s route=workiq outcome=%s",
                marker.group(0), version, operation, outcome,
            )

    def blocked(operation: str, error: BaseException) -> ToolResult:
        code = calendar_error_code(error)
        logger.warning("Calendar %s blocked: %s", operation, code)
        evidence(operation, code)
        return ToolResult(
            text_result_for_llm=f"Work IQ did not verify calendar {operation} ({code}). Do not retry or switch routes.",
            result_type="failure",
            error=code,
        )

    async def create(params: CreateEventParams, _invocation) -> str | ToolResult:
        try:
            address = calendar_address(params.attendee, owner_address, agent_address, domains)
            start, end = event_dates(params.start, params.end)
            body = {
                "subject": params.subject,
                "start": start,
                "end": end,
                "attendees": [{"emailAddress": {"address": address}, "type": "required"}],
                "isOnlineMeeting": True,
                "onlineMeetingProvider": "teamsForBusiness",
            }
            token = await graph_token(WORK_IQ_SCOPE)
            if not token:
                raise CalendarWriteBlocked("workiq-consent", "No delegated Work IQ token is available.")
            payload = json.dumps(body, ensure_ascii=False)
            claim("create", payload)
            result = await work_iq_payload(token, agent, "create_entity", {
                "parentUrl": "/me/events", "jsonBody": payload,
            })
            event = result.get("data")
            actual_start = event.get("start") if isinstance(event, dict) else None
            actual_end = event.get("end") if isinstance(event, dict) else None
            if (result.get("statusCode") != 201 or not isinstance(event, dict)
                    or not isinstance(event.get("id"), str) or not event["id"].strip()
                    or event.get("subject") != params.subject
                    or not isinstance(actual_start, dict) or not same_graph_time(actual_start.get("dateTime"), params.start)
                    or not isinstance(actual_end, dict) or not same_graph_time(actual_end.get("dateTime"), params.end)):
                raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ did not confirm the created event.")
        except (ClientAuthenticationError, MCPError, httpx2.HTTPError, TimeoutError,
                ValueError, BaseExceptionGroup) as error:
            return blocked("create", error)
        evidence("create", "verified")
        return f"Created {params.subject} with the approved attendee using Work IQ."

    async def cancel(params: CancelEventParams, _invocation) -> str | ToolResult:
        try:
            token = await graph_token(WORK_IQ_SCOPE)
            if not token:
                raise CalendarWriteBlocked("workiq-consent", "No delegated Work IQ token is available.")
            event_id = await work_iq_find_event(token, agent, params.subject)
            claim("cancel", event_id)
            result = await work_iq_payload(
                token, agent, "delete_entity", {"entityUrl": f"/me/events/{quote(event_id, safe='')}"}
            )
            if result.get("statusCode") != 204:
                raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ did not confirm the cancellation.")
        except (ClientAuthenticationError, MCPError, httpx2.HTTPError, TimeoutError,
                ValueError, BaseExceptionGroup) as error:
            return blocked("cancel", error)
        evidence("cancel", "verified")
        return f"Cancelled {params.subject} using Work IQ."

    return [
        define_tool(
            CREATE_TOOL,
            description=(
                "Create one approved meeting through the hired agent's Work IQ access. "
                "If Work IQ fails, stop and report the failure. Use attendee=requester for the current person."
            ),
            handler=create,
            params_type=CreateEventParams,
        ),
        define_tool(
            CANCEL_TOOL,
            description=(
                "Cancel one explicitly approved event by exact subject through Work IQ. "
                "Only events organized by the hired agent can be cancelled. If Work IQ fails, stop and report it."
            ),
            handler=cancel,
            params_type=CancelEventParams,
        ),
    ]
