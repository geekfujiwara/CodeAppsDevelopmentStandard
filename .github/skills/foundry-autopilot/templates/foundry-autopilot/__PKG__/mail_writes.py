"""Approved internal mail with deterministic Work IQ recovery."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
import httpx2
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, Field

from .calendar_writes import (
    CalendarWriteBlocked,
    definite_work_iq_rejection,
    fallback_code,
    work_iq_payload,
)
from .calendar_availability import WORK_IQ_SCOPE
from .teams_notice import AgentChatError, verify_private_agent_chat

logger = logging.getLogger(__name__)
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
SEND_TOOL = "send_approved_email"
_MARKER = re.compile(
    r"\baccept-[0-9a-f]{32}-internal-mail\b"
)


class SendEmailParams(BaseModel):
    recipient: str = Field(default="requester")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)


def mail_recovery_tool(tool_name: str, arguments: Any) -> str | None:
    name = (tool_name or "").casefold()
    args = arguments if isinstance(arguments, dict) else {}
    action = str(args.get("actionUrl") or "").casefold()
    if (
        (name.endswith("do_action") or "workiq" in name)
        and action.rstrip("/") == "/me/sendmail"
    ):
        return SEND_TOOL
    return None


def internal_address(
    alias: str, owner_address: str, domains: set[str]
) -> str:
    value = alias.strip().casefold()
    address = (
        owner_address.strip().casefold()
        if value in {"requester", "owner", "me", "myself"}
        else value
    )
    if (
        re.fullmatch(
            r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+",
            address,
        ) is None
        or address.rpartition("@")[2] not in domains
    ):
        raise ValueError(
            "Internal mail requires one configured internal recipient."
        )
    return address


async def send_with_graph(
    client: httpx.AsyncClient,
    token: str,
    chat_id: str,
    owner: str,
    agent: str,
    recipient: str,
    subject: str,
    body: str,
) -> None:
    await verify_private_agent_chat(client, token, chat_id, owner, agent)
    response = await client.post(
        f"{GRAPH_BASE}/me/sendMail",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{
                    "emailAddress": {"address": recipient},
                }],
            },
            "saveToSentItems": True,
        },
    )
    response.raise_for_status()
    if response.status_code != 202:
        raise ValueError("Microsoft Graph did not accept the approved email.")


def build_mail_write_tools(
    *, activity, graph_token, owner: str, agent: str,
    internal_domains: str, owner_address: str, version: str,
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
    domains = {
        item.strip().casefold()
        for item in internal_domains.split(",")
        if item.strip()
    }
    marker = _MARKER.search(question)

    def evidence(route: str, outcome: str, reason: str = "") -> None:
        if marker and version.isdecimal():
            suffix = f" fallbackReason={reason}" if reason else ""
            logger.info(
                "Mail write evidence: %s version=%s route=%s%s outcome=%s",
                marker.group(0),
                version,
                route,
                suffix,
                outcome,
            )

    async def send(
        params: SendEmailParams, _invocation
    ) -> str | ToolResult:
        try:
            recipient = internal_address(
                params.recipient, owner_address, domains
            )
            mail = {
                "message": {
                    "subject": params.subject,
                    "body": {
                        "contentType": "Text",
                        "content": params.body,
                    },
                    "toRecipients": [{
                        "emailAddress": {"address": recipient},
                    }],
                },
                "saveToSentItems": True,
            }
            token = await graph_token(WORK_IQ_SCOPE)
            if not token:
                raise CalendarWriteBlocked(
                    "workiq-consent",
                    "No delegated Work IQ token is available.",
                )
            await work_iq_payload(
                token,
                agent,
                "do_action",
                {
                    "actionUrl": "/me/sendMail",
                    "jsonBody": json.dumps(
                        mail, ensure_ascii=False
                    ),
                },
            )
        except (
            BaseExceptionGroup,
            CalendarWriteBlocked,
            ClientAuthenticationError,
            MCPError,
            ValueError,
            httpx2.HTTPError,
        ) as error:
            code = fallback_code(error)
            if not definite_work_iq_rejection(code):
                evidence("workiq", "blocked", code)
                return ToolResult(
                    text_result_for_llm=(
                        "The Work IQ mail write could not be verified; "
                        "no fallback was attempted."
                    ),
                    result_type="failure",
                    error=code,
                )
            try:
                graph = await graph_token(GRAPH_SCOPE)
                if not graph:
                    raise AgentChatError(
                        "no-agent-token",
                        "No delegated Graph token is available.",
                    )
                async with httpx.AsyncClient(
                    timeout=30, follow_redirects=False
                ) as client:
                    await send_with_graph(
                        client,
                        graph,
                        chat_id,
                        owner,
                        agent,
                        recipient,
                        params.subject,
                        params.body,
                    )
            except (
                AgentChatError, httpx.HTTPError, ValueError
            ) as graph_error:
                evidence("graph-fallback", "blocked", code)
                return ToolResult(
                    text_result_for_llm=(
                        "Neither the approved Work IQ route nor its "
                        "Graph fallback sent the email."
                    ),
                    result_type="failure",
                    error=(
                        graph_error.code
                        if isinstance(graph_error, AgentChatError)
                        else "graph-send-failed"
                    ),
                )
            evidence("graph-fallback", "verified", code)
            return (
                f"Sent one internal email to {recipient} with the exact "
                f"approved subject '{params.subject}'."
            )
        evidence("workiq", "verified")
        return (
            f"Sent one internal email to {recipient} using Work IQ with "
            f"the exact approved subject '{params.subject}'."
        )

    return [
        define_tool(
            SEND_TOOL,
            description=(
                "Send one explicitly approved internal email. This tool "
                "attempts Work IQ /me/sendMail first and, only after a "
                "definite consent or M365 policy denial, sends the exact "
                "same recipient, subject, and body with the hired agent's "
                "Graph Mail.Send permission."
            ),
            handler=send,
            params_type=SendEmailParams,
        )
    ]
