"""Approved calendar writes with a deterministic Work IQ first, Graph fallback path."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import httpx2
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import AwareDatetime, BaseModel, Field

from .calendar_availability import WORK_IQ_ENDPOINT, WORK_IQ_SCOPE
from .reactions import GRAPH_BASE
from .teams_notice import AgentChatError, verify_private_agent_chat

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


async def work_iq_payload(
    token: str, agent: str, tool: str, arguments: dict[str, Any],
) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx2.Timeout(60.0),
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
                result = await session.call_tool(tool, arguments) if verified else None
    if result is None:
        raise CalendarWriteBlocked("workiq-agent-identity", "Work IQ did not verify the hired agent identity.")
    payload = result.structured_content
    status = payload.get("statusCode") if isinstance(payload, dict) else None
    if type(status) is int and status >= 400:
        raise CalendarWriteBlocked(f"workiq-http-{status}", "Work IQ reported a downstream failure.")
    if result.is_error:
        denied = any(
            getattr(item, "text", "").strip().casefold() == "path is not in the policy allowlist."
            for item in result.content
        )
        raise CalendarWriteBlocked(
            "workiq-policy-denied" if denied else "workiq-tool-error",
            "Work IQ rejected the operation or returned an unverified outcome.",
        )
    if not isinstance(payload, dict):
        raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ returned no structured result.")
    return payload


async def create_with_graph(
    client: httpx.AsyncClient, token: str, chat_id: str, owner: str, agent: str,
    params: CreateEventParams, address: str,
) -> dict[str, Any]:
    await verify_private_agent_chat(client, token, chat_id, owner, agent)
    start, end = event_dates(params.start, params.end)
    response = await client.post(
        f"{GRAPH_BASE}/me/events",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "subject": params.subject,
            "start": start,
            "end": end,
            "attendees": [{"emailAddress": {"address": address}, "type": "required"}],
            "isOnlineMeeting": True,
            "onlineMeetingProvider": "teamsForBusiness",
        },
    )
    response.raise_for_status()
    payload = response.json()
    if (
        payload.get("subject") != params.subject
        or not same_graph_time((payload.get("start") or {}).get("dateTime"), params.start)
        or not same_graph_time((payload.get("end") or {}).get("dateTime"), params.end)
    ):
        raise ValueError("Microsoft Graph returned a different calendar event.")
    return payload


async def work_iq_find_event(token: str, agent: str, subject: str) -> str:
    escaped = subject.replace("'", "''")
    payload = await work_iq_payload(
        token, agent, "fetch",
        {"entityUrls": [f"/me/events?$filter=subject eq '{escaped}'&$select=id,subject"]},
    )
    rows = payload.get("results")
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("statusCode") != 200:
        raise CalendarWriteBlocked("workiq-event-unresolved", "Work IQ did not resolve one exact event.")
    events = (rows[0].get("data") or {}).get("value")
    matches = [item for item in events if item.get("subject") == subject] if isinstance(events, list) else []
    if len(matches) != 1 or not isinstance(matches[0].get("id"), str):
        raise CalendarWriteBlocked("workiq-event-unresolved", "Work IQ did not resolve one exact event.")
    return matches[0]["id"]


async def cancel_with_graph(
    client: httpx.AsyncClient, token: str, chat_id: str, owner: str, agent: str,
    organizer_address: str, subject: str,
) -> None:
    await verify_private_agent_chat(client, token, chat_id, owner, agent)
    response = await client.get(
        f"{GRAPH_BASE}/me/events",
        headers={"Authorization": f"Bearer {token}"},
        params={"$filter": f"subject eq '{subject.replace(chr(39), chr(39) * 2)}'",
                "$select": "id,subject,organizer"},
    )
    response.raise_for_status()
    events = [item for item in response.json().get("value", []) if item.get("subject") == subject]
    if len(events) != 1:
        raise ValueError("Microsoft Graph did not resolve one exact event to cancel.")
    organizer = ((events[0].get("organizer") or {}).get("emailAddress") or {}).get("address", "")
    if organizer.casefold() != organizer_address.casefold():
        raise ValueError("The exact subject resolves to an event organized by another user.")
    response = await client.delete(
        f"{GRAPH_BASE}/me/events/{events[0]['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    response.raise_for_status()
    if response.status_code not in {202, 204}:
        raise ValueError("Microsoft Graph did not cancel the exact event.")


def fallback_code(error: BaseException) -> str:
    if isinstance(error, BaseExceptionGroup):
        if error.subgroup((KeyboardInterrupt, SystemExit)):
            raise error
        codes = [fallback_code(item) for item in error.exceptions]
        return next((code for code in codes if definite_work_iq_rejection(code)), "workiq-transport")
    if isinstance(error, ClientAuthenticationError):
        return "workiq-consent"
    if isinstance(error, CalendarWriteBlocked):
        return error.code
    if isinstance(error, (httpx2.HTTPError, MCPError)):
        return "workiq-transport"
    return "workiq-invalid-result"


def definite_work_iq_rejection(code: str) -> bool:
    return code in {
        "workiq-consent", "workiq-policy-denied", "workiq-http-401",
        "workiq-http-403", "workiq-event-unresolved",
    }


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

    def evidence(operation: str, route: str, outcome: str, reason: str = "") -> None:
        marker = (_CREATE_MARKER if operation == "create" else _CANCEL_MARKER).search(question)
        if marker and version.isdecimal():
            suffix = f" fallbackReason={reason}" if reason else ""
            logger.info(
                "Calendar write evidence: %s version=%s operation=%s route=%s%s outcome=%s",
                marker.group(0), version, operation, route, suffix, outcome,
            )

    async def create(params: CreateEventParams, _invocation) -> str | ToolResult:
        try:
            address = calendar_address(params.attendee, owner_address, agent_address, domains)
            event_dates(params.start, params.end)
            start, end = graph_utc(params.start), graph_utc(params.end)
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
            await work_iq_payload(token, agent, "create_entity", {
                "parentUrl": "/me/events", "jsonBody": json.dumps(body, ensure_ascii=False),
            })
        except (
            ClientAuthenticationError, MCPError, httpx2.HTTPError, CalendarWriteBlocked,
            ValueError, BaseExceptionGroup,
        ) as error:
            code = fallback_code(error)
            if not definite_work_iq_rejection(code):
                evidence("create", "workiq", "blocked", code)
                return ToolResult(
                    text_result_for_llm="The Work IQ calendar write could not be verified; no fallback was attempted.",
                    result_type="failure",
                    error=code,
                )
            try:
                graph = await graph_token("https://graph.microsoft.com/.default")
                if not graph:
                    raise AgentChatError("no-agent-token", "No delegated Graph token is available.")
                async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
                    await create_with_graph(client, graph, chat_id, owner, agent, params, address)
            except (AgentChatError, httpx.HTTPError, ValueError) as graph_error:
                evidence("create", "graph-fallback", "blocked", code)
                return ToolResult(
                    text_result_for_llm="Neither the approved Work IQ route nor its Graph fallback created the event.",
                    result_type="failure",
                    error=graph_error.code if isinstance(graph_error, AgentChatError) else "graph-create-failed",
                )
            evidence("create", "graph-fallback", "verified", code)
            return (
                f"Created and invited the attendee to {params.subject}; "
                f"starts {params.start.isoformat()} and ends {params.end.isoformat()}."
            )
        evidence("create", "workiq", "verified")
        return f"Created {params.subject} with the approved attendee using Work IQ."

    async def cancel(params: CancelEventParams, _invocation) -> str | ToolResult:
        try:
            token = await graph_token(WORK_IQ_SCOPE)
            if not token:
                raise CalendarWriteBlocked("workiq-consent", "No delegated Work IQ token is available.")
            event_id = await work_iq_find_event(token, agent, params.subject)
            await work_iq_payload(
                token, agent, "delete_entity", {"entityUrl": f"/me/events/{event_id}"}
            )
        except (
            ClientAuthenticationError, MCPError, httpx2.HTTPError, CalendarWriteBlocked,
            ValueError, BaseExceptionGroup,
        ) as error:
            code = fallback_code(error)
            if not definite_work_iq_rejection(code):
                evidence("cancel", "workiq", "blocked", code)
                return ToolResult(
                    text_result_for_llm="The Work IQ cancellation could not be verified; no fallback was attempted.",
                    result_type="failure",
                    error=code,
                )
            try:
                graph = await graph_token("https://graph.microsoft.com/.default")
                if not graph:
                    raise AgentChatError("no-agent-token", "No delegated Graph token is available.")
                async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
                    await cancel_with_graph(
                        client, graph, chat_id, owner, agent, agent_address, params.subject
                    )
            except (AgentChatError, httpx.HTTPError, ValueError) as graph_error:
                evidence("cancel", "graph-fallback", "blocked", code)
                return ToolResult(
                    text_result_for_llm="Neither the approved Work IQ route nor its Graph fallback cancelled the event.",
                    result_type="failure",
                    error=graph_error.code if isinstance(graph_error, AgentChatError) else "graph-cancel-failed",
                )
            evidence("cancel", "graph-fallback", "verified", code)
            return f"Cancelled the exact event {params.subject}."
        evidence("cancel", "workiq", "verified")
        return f"Cancelled {params.subject} using Work IQ."

    return [
        define_tool(
            CREATE_TOOL,
            description=(
                "Create one approved meeting for the current verified requester. The tool first attempts Work IQ "
                "create_entity and, only on a definite consent or M365 policy denial, uses the hired agent's Graph "
                "calendar as a same-turn fallback. Use attendee=requester for the current person."
            ),
            handler=create,
            params_type=CreateEventParams,
        ),
        define_tool(
            CANCEL_TOOL,
            description=(
                "Cancel one explicitly approved event by exact subject. The tool first attempts Work IQ fetch and "
                "delete_entity and, only on a definite consent or M365 policy denial, uses the hired agent's Graph "
                "calendar as a same-turn fallback."
            ),
            handler=cancel,
            params_type=CancelEventParams,
        ),
    ]
