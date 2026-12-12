"""Approved internal mail using the hired agent's delegated Work IQ."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import urlencode

import httpx
import httpx2
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, Field

from .calendar_availability import WORK_IQ_ENDPOINT, WORK_IQ_SCOPE
from .teams_notice import AgentChatError, verify_private_agent_chat

logger = logging.getLogger(__name__)
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
SEND_TOOL = "send_approved_email"
READ_TOOL = "read_exact_sent_email"
_SEND_MARKER = re.compile(r"\baccept-[0-9a-f]{32}-internal-mail\b")
_READ_MARKER = re.compile(r"\baccept-[0-9a-f]{32}-mail-retrieve\b")


class MailWriteOutcomeKnown(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class WorkIQMailPolicyRejected(MailWriteOutcomeKnown):
    pass


class WorkIQMailOutcomeUnknown(MailWriteOutcomeKnown):
    pass


class SendEmailParams(BaseModel):
    recipient: str = Field(default="requester")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)


class ReadSentEmailParams(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body_contains: str = Field(min_length=1, max_length=200)


def mail_recovery_tool(tool_name: str, arguments: Any) -> str | None:
    name = (tool_name or "").casefold()
    args = arguments if isinstance(arguments, dict) else {}
    action = str(args.get("actionUrl") or "").casefold()
    if (
        (name.endswith("do_action") or "workiq" in name)
        and action.rstrip("/") == "/me/sendmail"
    ):
        return SEND_TOOL
    paths = args.get("entityUrls")
    if (
        (name.endswith("fetch") or "workiq" in name)
        and isinstance(paths, list)
        and any(
            "/mailfolders/sentitems" in str(path).casefold()
            for path in paths
        )
    ):
        return READ_TOOL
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


def result_payload(result) -> dict[str, Any]:
    payload = result.structured_content
    if isinstance(payload, dict):
        return payload
    content = result.content or []
    if len(content) == 1 and content[0].type == "text":
        try:
            parsed = json.loads(content[0].text)
        except (json.JSONDecodeError, TypeError) as error:
            raise WorkIQMailOutcomeUnknown(
                "workiq-indeterminate-result",
                "Work IQ returned a non-JSON mail result.",
            ) from error
        if isinstance(parsed, dict):
            return parsed
    raise WorkIQMailOutcomeUnknown(
        "workiq-indeterminate-result",
        "Work IQ returned no structured mail result.",
    )


async def verify_work_iq_agent(session, agent: str) -> None:
    identity = await session.call_tool(
        "fetch", {"entityUrls": ["/me?$select=id"]}
    )
    payload = result_payload(identity)
    rows = payload.get("results")
    if (
        identity.is_error
        or not isinstance(rows, list)
        or len(rows) != 1
        or rows[0].get("statusCode") != 200
        or str((rows[0].get("data") or {}).get("id") or "").casefold()
        != agent.casefold()
    ):
        raise WorkIQMailOutcomeUnknown(
            "workiq-agent-unverified",
            "Work IQ did not verify the hired agent identity.",
        )


async def call_work_iq(
    token: str, agent: str, tool: str, arguments: dict[str, Any]
):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx2.Timeout(60.0),
        follow_redirects=False,
    ) as http_client:
        async with streamable_http_client(
            WORK_IQ_ENDPOINT,
            http_client=http_client,
            terminate_on_close=False,
        ) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                await verify_work_iq_agent(session, agent)
                return await session.call_tool(tool, arguments)


async def work_iq_send(
    token: str, agent: str, mail: dict[str, Any]
) -> None:
    result = await call_work_iq(
        token,
        agent,
        "do_action",
        {
            "actionUrl": "/me/sendMail",
            "jsonBody": json.dumps(mail, ensure_ascii=False),
        },
    )
    payload = result.structured_content
    if result.is_error and any(
        getattr(item, "text", "").strip().casefold() in {
            "path is not in the policy allowlist.", "access denied by workiq policy.",
        } for item in result.content
    ):
        raise WorkIQMailPolicyRejected("workiq-policy-denied", "Work IQ denied the approved sendMail action.")
    status = (payload if isinstance(payload, dict) else result_payload(result)).get("statusCode")
    if type(status) is int and status in {401, 403}:
        raise WorkIQMailPolicyRejected(
            f"workiq-http-{status}",
            "Work IQ explicitly denied the approved sendMail action.",
        )
    if (
        result.is_error
        or type(status) is not int
        or not 200 <= status < 300
    ):
        raise WorkIQMailOutcomeUnknown(
            "workiq-indeterminate-send",
            "Work IQ did not prove whether the mail was accepted.",
        )


async def work_iq_read_sent(
    token: str, agent: str, subject: str
) -> list[dict[str, Any]]:
    filter_value = f"subject eq '{subject.replace(chr(39), chr(39) * 2)}'"
    path = "/me/mailFolders/SentItems/messages?" + urlencode({
        "$filter": filter_value,
        "$select": "id,subject,body,internetMessageId",
        "$top": "2",
    })
    result = await call_work_iq(
        token, agent, "fetch", {"entityUrls": [path]}
    )
    payload = result_payload(result)
    rows = payload.get("results")
    if (
        result.is_error
        or not isinstance(rows, list)
        or len(rows) != 1
        or rows[0].get("statusCode") != 200
        or not isinstance((rows[0].get("data") or {}).get("value"), list)
    ):
        raise WorkIQMailOutcomeUnknown(
            "workiq-read-unverified",
            "Work IQ did not return one verifiable Sent Items result.",
        )
    return rows[0]["data"]["value"]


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
    send_marker = _SEND_MARKER.search(question)
    read_marker = _READ_MARKER.search(question)
    send_attempted = False

    def evidence(operation: str, outcome: str) -> None:
        marker = send_marker if operation == "send" else read_marker
        if marker and version.isdecimal():
            logger.info(
                "Mail %s evidence: %s version=%s route=workiq outcome=%s",
                operation, marker.group(0), version, outcome,
            )

    def blocked(operation: str, error: BaseException) -> ToolResult:
        if isinstance(error, BaseExceptionGroup):
            if error.subgroup(lambda item: not isinstance(
                item, (BaseExceptionGroup, ClientAuthenticationError, MCPError, httpx2.HTTPError,
                       TimeoutError, ValueError)
            )):
                raise error
            known = error.subgroup(MailWriteOutcomeKnown)
            if known is not None:
                return blocked(operation, known.exceptions[0])
        code = (error.code if isinstance(error, (MailWriteOutcomeKnown, AgentChatError))
                else "workiq-consent" if isinstance(error, ClientAuthenticationError)
                else "workiq-indeterminate-send" if operation == "send" else "workiq-read-unverified")
        logger.warning("Mail %s blocked: %s", operation, code)
        evidence(operation, code)
        return ToolResult(
            text_result_for_llm=f"Work IQ did not verify mail {operation} ({code}). Do not retry or switch routes.",
            result_type="failure",
            error=code,
        )

    async def send(
        params: SendEmailParams, _invocation
    ) -> str | ToolResult:
        nonlocal send_attempted
        if send_attempted:
            return ToolResult(
                text_result_for_llm=(
                    "This turn already attempted the approved mail. "
                    "Do not retry; an additional send could duplicate it."
                ),
                result_type="failure",
                error="duplicate-mail-attempt",
            )
        try:
            recipient = internal_address(
                params.recipient, owner_address, domains
            )
            graph = await graph_token(GRAPH_SCOPE)
            if not graph:
                raise WorkIQMailOutcomeUnknown(
                    "mail-chat-unverified",
                    "The private Teams chat could not be verified.",
                )
            async with httpx.AsyncClient(
                timeout=20, follow_redirects=False
            ) as identity_client:
                await verify_private_agent_chat(
                    identity_client, graph, chat_id, owner, agent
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
            send_attempted = True
            work_iq = await graph_token(WORK_IQ_SCOPE)
            if not work_iq:
                raise WorkIQMailOutcomeUnknown(
                    "workiq-indeterminate-token",
                    "Work IQ delegated access did not return a verifiable token.",
                )
            await work_iq_send(work_iq, agent, mail)
        except (ClientAuthenticationError, MCPError, httpx.HTTPError, httpx2.HTTPError,
                TimeoutError, ValueError, BaseExceptionGroup) as error:
            return blocked("send", error)
        evidence("send", "verified")
        return (
            f"Sent one internal email to {recipient} using Work IQ with "
            f"the exact approved subject '{params.subject}'."
        )

    async def read(
        params: ReadSentEmailParams, _invocation
    ) -> str | ToolResult:
        try:
            graph = await graph_token(GRAPH_SCOPE)
            if not graph:
                raise WorkIQMailOutcomeUnknown(
                    "mail-chat-unverified",
                    "The private Teams chat could not be verified.",
                )
            async with httpx.AsyncClient(
                timeout=20, follow_redirects=False
            ) as client:
                await verify_private_agent_chat(
                    client, graph, chat_id, owner, agent
                )
            token = await graph_token(WORK_IQ_SCOPE)
            if not token:
                raise WorkIQMailOutcomeUnknown(
                    "workiq-indeterminate-token",
                    "Work IQ delegated access did not return a verifiable token.",
                )
            rows = await work_iq_read_sent(
                token, agent, params.subject
            )
            if len(rows) != 1:
                raise WorkIQMailOutcomeUnknown(
                    "mail-result-ambiguous",
                    "The exact Sent Items subject did not resolve to one message.",
                )
            row = rows[0]
            if str(row.get("subject") or "") != params.subject:
                raise WorkIQMailOutcomeUnknown(
                    "mail-subject-mismatch",
                    "The Work IQ result does not match the exact subject.",
                )
            body = row.get("body")
            text = (
                body.get("content")
                if isinstance(body, dict)
                else str(body or "")
            )
            if params.body_contains not in text:
                raise WorkIQMailOutcomeUnknown(
                    "mail-canary-missing",
                    "The exact sent-mail body fragment was not found.",
                )
        except (ClientAuthenticationError, MCPError, httpx.HTTPError, httpx2.HTTPError,
                TimeoutError, ValueError, BaseExceptionGroup) as error:
            return blocked("read", error)
        evidence("read", "verified")
        return json.dumps(
            {
                "subject": params.subject,
                "body": text,
                "internetMessageId": row.get("internetMessageId") or "",
            },
            ensure_ascii=False,
        )

    return [
        define_tool(
            SEND_TOOL,
            description=(
                "Send one explicitly approved internal email after verifying "
                "the authenticated owner/agent private chat. Work IQ is the only "
                "send route. Report a refusal or unverified outcome without retrying."
            ),
            handler=send,
            params_type=SendEmailParams,
        ),
        define_tool(
            READ_TOOL,
            description=(
                "Read one exact message from the hired agent's Sent Items and "
                "verify both its subject and a required body fragment through "
                "the same verified Work IQ route. No unrelated fetch satisfies "
                "this tool."
            ),
            handler=read,
            params_type=ReadSentEmailParams,
        ),
    ]
