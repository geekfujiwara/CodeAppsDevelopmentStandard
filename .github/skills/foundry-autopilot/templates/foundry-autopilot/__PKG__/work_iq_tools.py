"""Use the current Foundry request's delegated identity for Work IQ in a private Teams chat."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

import httpx
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel, Field

from .teams_notice import AgentChatError, verify_private_agent_chat

logger = logging.getLogger(__name__)
FOUNDRY_CALL_ID_HEADER = "x-agent-foundry-call-id"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
ASK = "work_iq_ask"
READ = "work_iq_read"
_call_id: ContextVar[str | None] = ContextVar("work_iq_gateway_call_id", default=None)
_marker = re.compile(r"^テスト識別子: (accept-[0-9a-f]{32}-workiq-ask)(?:\r?\n|$)")


class WorkIQFailure(ValueError):
    """A safe error code and an explanation suitable for the authenticated requester."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AskParams(BaseModel):
    pass


class ReadParams(BaseModel):
    operation: Literal["fetch", "call_function", "discover", "get_schema", "list_agents", "retrieve", "search_paths"]
    arguments: dict[str, Any] = Field(default_factory=dict)


@contextmanager
def work_iq_gateway_call(value: str | None) -> Iterator[None]:
    # Do not accept client-supplied aliases, cache the ID, or use it outside this turn.
    safe = value if value and re.fullmatch(r"[\x21-\x7e]{1,2048}", value) else None
    before = _call_id.set(safe)
    try:
        yield
    finally:
        _call_id.reset(before)


def runtime_toolbox_url(project: str, agent: str, version: str) -> str:
    project = project.rstrip("/")
    if not (re.fullmatch(r"https://[a-z0-9-]+\.services\.ai\.azure\.com/api/projects/[a-zA-Z0-9_.-]+", project)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", agent)
            and re.fullmatch(r"[1-9][0-9]*", version)):
        raise ValueError("Work IQ requires the current Foundry project and a pinned catalog version.")
    return f"{project}/toolboxes/{agent}-work-iq-runtime/versions/{version}/mcp?api-version=v1"


async def call_tool(
    client: httpx.AsyncClient, endpoint: str, headers: dict[str, str], tool: str, arguments: dict,
) -> dict:
    response = await client.post(endpoint, headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": f"workiq___{tool}", "arguments": arguments},
    })
    if response.status_code != 200:
        raise WorkIQFailure(f"http-{response.status_code}", f"Foundry Work IQ returned HTTP {response.status_code}.")
    packet = response.json()
    if "error" in packet:
        code = packet["error"].get("code")
        raise WorkIQFailure(f"mcp-{code}" if isinstance(code, int) else "mcp-error",
                            "Foundry did not authorize or complete the Work IQ request.")
    result = packet.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        raise WorkIQFailure("tool-error", "Work IQ rejected the request. Do not retry with another identity.")
    return result


async def require_requester(
    client: httpx.AsyncClient, endpoint: str, headers: dict[str, str], requester: str,
) -> None:
    result = await call_tool(client, endpoint, headers, "fetch", {"entityUrls": ["/me?$select=id"]})
    payload = result.get("structuredContent")
    if not payload:
        content = result.get("content") or []
        if len(content) != 1 or content[0].get("type") != "text":
            raise WorkIQFailure("requester-unverified", "Work IQ did not identify the signed-in user.")
        payload = json.loads(content[0]["text"])
    rows = payload.get("results") or []
    if (len(rows) != 1 or rows[0].get("statusCode") != 200
            or (rows[0].get("data") or {}).get("id", "").casefold() != requester.casefold()):
        raise WorkIQFailure("requester-mismatch", "The delegated Work IQ user does not match the Teams requester.")


def redact_links(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: redact_links(item) for key, item in value.items()
                if key.casefold() not in {"@microsoft.graph.downloadurl", "accesstoken", "refreshtoken", "uploadurl"}
                and "downloadurl" not in key.casefold()}
    if isinstance(value, list):
        return [redact_links(item) for item in value]
    return value


def read_output(result: dict) -> str:
    if payload := result.get("structuredContent"):
        rows = payload.get("results") or []
        if any(isinstance(row.get("statusCode"), int) and row["statusCode"] >= 400 for row in rows):
            raise WorkIQFailure("read-denied", "Work IQ could not read every requested resource.")
        text = json.dumps(redact_links(payload), ensure_ascii=False)
    else:
        text = "\n".join(part["text"] for part in result.get("content", []) if part.get("type") == "text")
    if not text or len(text) > 24_000:
        raise WorkIQFailure("read-result-size", "Work IQ returned no result or too much data. Narrow the request.")
    return text


def build_work_iq_tools(
    *, context, endpoint: str, owner: str, zone: str,
    graph_token: Callable[[str], Awaitable[str | None]], foundry_token: Callable[[], Awaitable[str]],
) -> list[Tool]:
    activity = context.activity
    sender = getattr(activity.from_property, "aad_object_id", None)
    chat_id = getattr(activity.conversation, "id", None)
    question = (activity.text or "").strip()
    if not (activity.type == "message" and str(activity.channel_id).startswith("msteams")
            and owner and sender == owner and chat_id and activity.id and question):
        return []
    match = _marker.match(question)
    version = os.getenv("FOUNDRY_AGENT_VERSION", "")
    # Keep the actual request ID with this turn's handler, not with a global user or cached session.
    call_id = _call_id.get()

    async def invoke(operation: str, arguments: dict) -> dict:
        if not call_id:
            raise WorkIQFailure("no-caller-context", "Foundry did not pass this Teams user's delegated context.")
        token = await graph_token(GRAPH_SCOPE)
        if not token:
            raise WorkIQFailure("no-teams-identity", "The private Teams chat could not be verified.")
        async with httpx.AsyncClient(timeout=100, follow_redirects=False) as client:
            await verify_private_agent_chat(client, token, chat_id, owner)
            headers = {"Authorization": f"Bearer {await foundry_token()}", FOUNDRY_CALL_ID_HEADER: call_id}
            await require_requester(client, endpoint, headers, owner)
            return await call_tool(client, endpoint, headers, operation, arguments)

    def failure(error: Exception) -> ToolResult:
        code = error.code if isinstance(error, (WorkIQFailure, AgentChatError)) else "transport-or-invalid-result"
        detail = str(error) if isinstance(error, (WorkIQFailure, AgentChatError)) else "The Work IQ response could not be verified."
        logger.warning("Work IQ execution blocked: %s", code)
        if match and version.isdecimal():
            logger.info("Work IQ Ask evidence: %s version=%s outcome=%s", match[1], version, code)
        return ToolResult(text_result_for_llm=f"{detail} Do not claim you read the user's data.",
                          result_type="failure", error=code)

    async def ask(_params: AskParams, _invocation) -> str | ToolResult:
        try:
            if len(question) > 4000:
                raise WorkIQFailure("question-size", "Use a shorter message for Work IQ Ask.")
            result = await invoke("ask", {"question": question, "timeZone": zone})
            answer = (result.get("structuredContent") or {}).get("answer")
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 24_000:
                raise WorkIQFailure("ask-empty", "Work IQ Ask returned no verifiable answer.")
        except (httpx.HTTPError, ClientAuthenticationError, KeyError, TypeError, ValueError) as error:
            return failure(error)
        if match and version.isdecimal():
            logger.info("Work IQ Ask evidence: %s version=%s outcome=verified", match[1], version)
            for value in sorted(set(re.findall(r"(?<![\w-])[a-f0-9]{32}(?![\w-])", answer)))[:4]:
                digest = hashlib.sha256(value.encode("ascii")).hexdigest()
                logger.info("Work IQ Ask fixture: %s version=%s sha256=%s", match[1], version, digest)
        return answer

    async def read(params: ReadParams, _invocation) -> str | ToolResult:
        try:
            if len(json.dumps(params.arguments, ensure_ascii=False)) > 4000:
                raise WorkIQFailure("read-query-size", "Narrow the Work IQ query.")
            return read_output(await invoke(params.operation, params.arguments))
        except (httpx.HTTPError, ClientAuthenticationError, KeyError, TypeError, ValueError) as error:
            return failure(error)

    return [
        define_tool(ASK, description="Ask Microsoft 365 Work IQ about the verified Teams user's data using the "
                    "user's current question. Use only when the user explicitly requests integrated Work IQ Ask.",
                    handler=ask, params_type=AskParams, skip_permission=True),
        define_tool(READ, description="Read Work IQ metadata or structured results as the verified Teams requester. "
                    "Use narrow filters and explicit resource paths. Cannot send, share, edit, or delete anything.",
                    handler=read, params_type=ReadParams, skip_permission=True),
    ]
