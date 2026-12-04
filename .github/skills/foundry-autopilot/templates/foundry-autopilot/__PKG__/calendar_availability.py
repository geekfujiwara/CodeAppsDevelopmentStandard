"""Read Exchange free/busy using the hired agent's delegated identity."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
import httpx2
from mcp.shared.exceptions import MCPError
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from pydantic import AwareDatetime, BaseModel

from .reactions import GRAPH_BASE
from .teams_notice import AgentChatError, verify_private_agent_chat

logger = logging.getLogger(__name__)
AVAILABILITY_TOOL = "get_calendar_availability"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
WORK_IQ_SCOPE = "api://workiq.svc.cloud.microsoft/.default"
WORK_IQ_ENDPOINT = "https://workiq.svc.cloud.microsoft/mcp"
INTERVAL_MINUTES = 30
_MARKER = re.compile(r"^テスト識別子: (accept-[0-9a-f]{32}-agent-calendar-availability)(?:\r?\n|$)")


class AvailabilityParams(BaseModel):
    address: str = "requester"
    start: AwareDatetime
    end: AwareDatetime


def is_calendar_availability_request(message: str) -> bool:
    text = (message or "").casefold()
    calendar = any(term in text for term in (
        "予定", "会議", "予定表", "calendar", "meeting", "schedule",
    ))
    availability = any(term in text for term in (
        "空き", "候補", "空いて", "free/busy", "freebusy", "availability",
    ))
    return calendar and availability


def resolve_availability_address(
    params: AvailabilityParams, requester: str, teammate: str,
) -> AvailabilityParams:
    addresses = {
        "requester": requester.strip().lower(),
        "owner": requester.strip().lower(),
        "teammate": teammate.strip().lower(),
        "agent": teammate.strip().lower(),
    }
    address = params.address.strip().lower()
    if address not in addresses:
        return params
    resolved = addresses[address]
    if not resolved:
        raise ValueError("availability-address-unavailable")
    return AvailabilityParams(address=resolved, start=params.start, end=params.end)


def graph_utc(value: datetime) -> dict[str, str]:
    return {"dateTime": value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(), "timeZone": "UTC"}


async def read_availability(client, token: str, chat_id: str, owner: str, agent: str,
                            domains: set[str], params: AvailabilityParams) -> str:
    address = params.address.strip().lower()
    if (re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", address) is None
            or address.rpartition("@")[2] not in domains):
        raise ValueError("Specify one mailbox in a configured internal domain.")
    start = params.start.astimezone(timezone.utc)
    end = params.end.astimezone(timezone.utc)
    duration = end - start
    if not timedelta(0) < duration <= timedelta(days=7):
        raise ValueError("Specify an end after the start, within seven days.")
    slots, remainder = divmod(duration, timedelta(minutes=INTERVAL_MINUTES))
    expected_length = slots + bool(remainder)

    await verify_private_agent_chat(client, token, chat_id, owner, agent)
    response = await client.post(f"{GRAPH_BASE}/me/calendar/getSchedule",
                                 headers={"Authorization": f"Bearer {token}"}, json={
        "schedules": [address],
        "startTime": graph_utc(start),
        "endTime": graph_utc(end),
        "availabilityViewInterval": INTERVAL_MINUTES,
    })
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("Exchange did not return a single requested mailbox.")
    row = rows[0]
    schedule_id = row.get("scheduleId")
    if not isinstance(schedule_id, str) or schedule_id.casefold() != address or row.get("error"):
        raise ValueError("Exchange did not return availability for the requested mailbox.")
    view = row.get("availabilityView")
    if not isinstance(view, str) or len(view) != expected_length or re.fullmatch(r"[0-4]+", view) is None:
        raise ValueError("Exchange returned an incomplete or invalid availability view.")
    # Do not expose scheduleItems (which can include subjects, locations and private event metadata).
    return json.dumps({
        "start": start.isoformat(), "end": end.isoformat(),
        "intervalMinutes": INTERVAL_MINUTES, "availabilityView": view,
    })


def calendar_request(params: AvailabilityParams, domains: set[str]) -> tuple[str, datetime, datetime]:
    address = params.address.strip().lower()
    if (re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", address) is None
            or address.rpartition("@")[2] not in domains):
        raise ValueError("Specify one mailbox in a configured internal domain.")
    start = params.start.astimezone(timezone.utc)
    end = params.end.astimezone(timezone.utc)
    if not timedelta(0) < end - start <= timedelta(days=7):
        raise ValueError("Specify an end after the start, within seven days.")
    return address, start, end


def schedule_payload(payload: dict, address: str, expected_length: int) -> str:
    rows = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("Exchange did not return a single requested mailbox.")
    row = rows[0]
    schedule_id = row.get("scheduleId")
    if not isinstance(schedule_id, str) or schedule_id.casefold() != address or row.get("error"):
        raise ValueError("Exchange did not return availability for the requested mailbox.")
    view = row.get("availabilityView")
    if not isinstance(view, str) or len(view) != expected_length or re.fullmatch(r"[0-4]+", view) is None:
        raise ValueError("Exchange returned an incomplete or invalid availability view.")
    return view


def work_iq_fallback_reason(error: BaseException) -> str:
    if isinstance(error, ClientAuthenticationError):
        return "workiq-consent"
    if isinstance(error, BaseExceptionGroup):
        for item in error.exceptions:
            reason = work_iq_fallback_reason(item)
            if reason.startswith("workiq-") and reason != "workiq-transport":
                return reason
        return "workiq-transport"
    if isinstance(error, (MCPError, httpx2.HTTPError, TimeoutError)):
        return "workiq-transport"
    if isinstance(error, (KeyError, TypeError, ValueError)):
        text = str(error)
        return text if re.fullmatch(r"[a-z0-9-]{1,80}", text) else "workiq-invalid-result"
    return "workiq-transport"


async def read_work_iq_availability(token: str, agent: str, params: AvailabilityParams,
                                    domains: set[str]) -> str:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    address, start, end = calendar_request(params, domains)
    slots, remainder = divmod(end - start, timedelta(minutes=INTERVAL_MINUTES))
    expected_length = slots + bool(remainder)
    body = {
        "schedules": [address],
        "startTime": graph_utc(start),
        "endTime": graph_utc(end),
        "availabilityViewInterval": INTERVAL_MINUTES,
    }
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
                identity = await session.call_tool("fetch", {
                    "entityUrls": ["/me?$select=id"],
                })
                if identity.is_error:
                    raise ValueError("workiq-identity-denied")
                identity_payload = identity.structured_content or {}
                results = identity_payload.get("results") if isinstance(identity_payload, dict) else None
                if (not isinstance(results, list) or len(results) != 1
                        or results[0].get("statusCode") != 200
                        or (results[0].get("data") or {}).get("id") != agent):
                    raise ValueError("workiq-agent-identity")
                action = await session.call_tool("do_action", {
                    "actionUrl": "/me/calendar/getSchedule",
                    "jsonBody": json.dumps(body, ensure_ascii=False),
                })
                payload = action.structured_content
                if action.is_error or not isinstance(payload, dict):
                    raise ValueError("workiq-policy-denied")
                status = payload.get("statusCode")
                if status != 200:
                    raise ValueError(f"workiq-http-{status}" if isinstance(status, int) else "workiq-policy-denied")
                data = payload.get("data")
                if not isinstance(data, dict):
                    raise ValueError("workiq-invalid-result")
    view = schedule_payload(data, address, expected_length)
    return json.dumps({
        "route": "workiq", "start": start.isoformat(), "end": end.isoformat(),
        "intervalMinutes": INTERVAL_MINUTES, "availabilityView": view,
    })


def build_calendar_availability(
    *, activity, graph_token, owner: str, agent: str, internal_domains: str, version: str,
    owner_address: str = "", agent_address: str = "",
) -> Tool | None:
    chat_id = getattr(activity.conversation, "id", None)
    requester = getattr(activity.from_property, "aad_object_id", None)
    if not (activity.type == "message" and str(activity.channel_id).startswith("msteams")
            and requester and requester == owner and chat_id and activity.id):
        return None
    marker = _MARKER.match(activity.text or "")
    domains = {value.strip().lower() for value in internal_domains.split(",") if value.strip()}

    def evidence(route: str, outcome: str, fallback_reason: str = "") -> None:
        if marker and version.isdecimal():
            reason = f" fallbackReason={fallback_reason}" if fallback_reason else ""
            logger.info(
                "Calendar availability evidence: %s version=%s route=%s%s outcome=%s",
                marker[1], version, route, reason, outcome,
            )

    async def availability(params: AvailabilityParams, _invocation) -> str | ToolResult:
        fallback_reason = ""
        try:
            params = resolve_availability_address(params, owner_address, agent_address)
            graph = await graph_token(GRAPH_SCOPE)
            if not graph:
                raise AgentChatError("no-agent-token", "No delegated Graph token for the hired agent user.")
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as identity_client:
                await verify_private_agent_chat(identity_client, graph, chat_id, owner, agent)
            try:
                work_iq = await graph_token(WORK_IQ_SCOPE)
                if work_iq:
                    result = await read_work_iq_availability(work_iq, agent, params, domains)
                    evidence("workiq", "verified")
                    return result
                fallback_reason = "workiq-token-unavailable"
            except (ClientAuthenticationError, MCPError, httpx2.HTTPError,
                    TimeoutError, KeyError, TypeError, ValueError) as error:
                fallback_reason = work_iq_fallback_reason(error)
            except BaseExceptionGroup as error:
                if error.subgroup((KeyboardInterrupt, SystemExit)):
                    raise
                fallback_reason = work_iq_fallback_reason(error)
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
                result = await read_availability(client, graph, chat_id, owner, agent, domains, params)
        except (httpx.HTTPError, ValueError) as error:
            if isinstance(error, AgentChatError):
                code, detail = error.code, str(error)
            elif isinstance(error, httpx.HTTPStatusError):
                code = f"graph-{error.response.status_code}"
                detail = "Exchange or Teams did not permit or complete the availability lookup."
            elif isinstance(error, httpx.HTTPError):
                code, detail = "transport-error", "The availability lookup did not complete."
            else:
                code, detail = "invalid-request-or-result", "The mailbox, period, or Exchange response could not be verified."
            logger.warning("Calendar availability blocked: %s", code)
            evidence("graph-fallback", code, fallback_reason)
            return ToolResult(text_result_for_llm=f"{detail} Do not infer free time or retry using another identity.",
                              result_type="failure", error=code)
        evidence("graph-fallback", "verified", fallback_reason or "workiq-unavailable")
        return result

    return define_tool(
        AVAILABILITY_TOOL,
        description="Read free/busy for one internal SMTP address in the verified Teams 1:1. First use Work IQ "
                    "fetch + do_action with the hired agent's token; only a verified Work IQ error, missing consent, "
                    "or tenant-policy denial activates the Microsoft Graph getSchedule fallback. "
                    "Use address=requester for the person currently asking, address=teammate for this hired agent, "
                    "or a concrete internal SMTP address. Provide start and end as ISO 8601 with offsets. "
                    "Each 30-minute slot is 0 (free or working elsewhere), 1 (tentative), 2 (busy), "
                    "3 (out of office), or 4 (working elsewhere if surfaced). Never returns event details.",
        handler=availability, params_type=AvailabilityParams, skip_permission=True,
    )
