"""Use Work IQ with the verified Teams requester or hired agent identity."""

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
from urllib.parse import urlencode

import httpx
import httpx2
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, Field

from .teams_notice import AgentChatError, verify_private_agent_chat

logger = logging.getLogger(__name__)
FOUNDRY_CALL_ID_HEADER = "x-agent-foundry-call-id"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
WORK_IQ_SCOPE = "api://workiq.svc.cloud.microsoft/.default"
WORK_IQ_ENDPOINT = "https://workiq.svc.cloud.microsoft/mcp"
ASK = "work_iq_ask"
READ = "work_iq_read"
PEOPLE = "search_company_people"
_call_id: ContextVar[str | None] = ContextVar("work_iq_gateway_call_id", default=None)
_marker = re.compile(r"^テスト識別子: (accept-[0-9a-f]{32}-workiq-ask)(?:\r?\n|$)")
_people_marker = re.compile(
    r"^テスト識別子: (accept-[0-9a-f]{32}-workiq-people)(?:\r?\n|$)"
)
DIRECTORY_FIELDS = (
    "id,displayName,mail,userPrincipalName,jobTitle,department,"
    "officeLocation,accountEnabled,userType"
)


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


class PeopleSearchParams(BaseModel):
    query: str = Field(
        default="",
        max_length=80,
        pattern=r'^[^"\r\n\\]*$',
        description=(
            "A person's name or name fragment. Leave empty only for a short list "
            "of active employee-directory accounts."
        ),
    )
    limit: int = Field(default=10, ge=1, le=25)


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


def people_search_path(query: str, limit: int) -> str:
    clean = query.strip()
    if len(clean) > 80 or re.search(r'["\r\n\\]', clean):
        raise ValueError("The people search query is invalid.")
    parameters = {
        "$filter": "accountEnabled eq true and userType eq 'Member'",
        "$select": DIRECTORY_FIELDS,
        "$top": str(limit),
    }
    if clean:
        parameters["$search"] = f'"displayName:{clean}"'
    return f"/users?{urlencode(parameters)}"


def people_result(result: Any) -> list[dict[str, Any]]:
    if getattr(result, "is_error", False):
        raise WorkIQFailure(
            "people-search-denied",
            "Work IQ did not authorize the employee-directory search.",
        )
    payload = getattr(result, "structured_content", None) or {}
    rows = payload.get("results") if isinstance(payload, dict) else None
    if (
        not isinstance(rows, list)
        or len(rows) != 1
        or rows[0].get("statusCode") != 200
    ):
        raise WorkIQFailure(
            "people-search-result",
            "Work IQ did not return one verifiable employee-directory result.",
        )
    values = (rows[0].get("data") or {}).get("value")
    if not isinstance(values, list):
        raise WorkIQFailure(
            "people-search-shape",
            "Work IQ returned an unexpected employee-directory shape.",
        )
    people = []
    for value in values:
        if not isinstance(value, dict):
            continue
        name = str(value.get("displayName") or "").strip()
        if (
            not name
            or value.get("accountEnabled") is not True
            or value.get("userType") != "Member"
        ):
            continue
        people.append({
            "id": str(value.get("id") or ""),
            "displayName": name,
            "mail": str(value.get("mail") or ""),
            "userPrincipalName": str(value.get("userPrincipalName") or ""),
            "jobTitle": str(value.get("jobTitle") or ""),
            "department": str(value.get("department") or ""),
            "officeLocation": str(value.get("officeLocation") or ""),
        })
    return people


def build_work_iq_tools(
    *, context, endpoint: str, owner: str, agent: str, zone: str,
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
    people_match = _people_marker.match(question)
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

    async def search_people(params: PeopleSearchParams, _invocation) -> str | ToolResult:
        try:
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", agent):
                raise WorkIQFailure(
                    "agent-identity-unavailable",
                    "The hired agent identity is unavailable for employee-directory search.",
                )
            graph = await graph_token(GRAPH_SCOPE)
            if not graph:
                raise WorkIQFailure(
                    "no-agent-token",
                    "The private Teams chat could not be verified for Work IQ.",
                )
            async with httpx.AsyncClient(
                timeout=20, follow_redirects=False
            ) as identity_client:
                await verify_private_agent_chat(
                    identity_client, graph, chat_id, owner, agent
                )
            token = await graph_token(WORK_IQ_SCOPE)
            if not token:
                raise WorkIQFailure(
                    "workiq-token-unavailable",
                    "Work IQ delegated access is not available for the hired agent user.",
                )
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
                        identity = await session.call_tool(
                            "fetch", {"entityUrls": ["/me?$select=id"]}
                        )
                        identity_rows = (
                            (identity.structured_content or {}).get("results")
                            if not identity.is_error
                            else None
                        )
                        if (
                            not isinstance(identity_rows, list)
                            or len(identity_rows) != 1
                            or identity_rows[0].get("statusCode") != 200
                            or str((identity_rows[0].get("data") or {}).get("id") or "").casefold()
                            != agent.casefold()
                        ):
                            raise WorkIQFailure(
                                "workiq-agent-identity",
                                "Work IQ did not verify the hired agent identity.",
                            )
                        people = people_result(
                            await session.call_tool(
                                "fetch",
                                {"entityUrls": [
                                    people_search_path(params.query, params.limit)
                                ]},
                            )
                        )
        except (
            AgentChatError,
            ClientAuthenticationError,
            MCPError,
            httpx.HTTPError,
            httpx2.HTTPError,
            KeyError,
            TypeError,
            ValueError,
        ) as error:
            code = error.code if isinstance(error, (WorkIQFailure, AgentChatError)) else (
                "people-search-transport"
            )
            logger.warning("Work IQ employee-directory search blocked: %s", code)
            if people_match and version.isdecimal():
                logger.info(
                    "Work IQ people evidence: %s version=%s outcome=%s",
                    people_match[1], version, code,
                )
            return ToolResult(
                text_result_for_llm=(
                    f"{str(error)} Do not claim that the employee is absent; the "
                    "Work IQ directory lookup was not completed."
                ),
                result_type="failure",
                error=code,
            )
        except BaseExceptionGroup as errors:
            if errors.subgroup((KeyboardInterrupt, SystemExit)):
                raise
            code = "people-search-transport"
            logger.warning("Work IQ employee-directory search blocked: %s", code)
            if people_match and version.isdecimal():
                logger.info(
                    "Work IQ people evidence: %s version=%s outcome=%s",
                    people_match[1], version, code,
                )
            return ToolResult(
                text_result_for_llm=(
                    "The Work IQ directory transport did not complete. Do not claim "
                    "that the employee is absent."
                ),
                result_type="failure",
                error=code,
            )
        if people_match and version.isdecimal():
            logger.info(
                "Work IQ people evidence: %s version=%s route=workiq "
                "queryHash=%s count=%d outcome=verified",
                people_match[1],
                version,
                hashlib.sha256(params.query.strip().casefold().encode()).hexdigest(),
                len(people),
            )
        return json.dumps(
            {
                "route": "workiq",
                "identity": "hired-agent-user",
                "query": params.query.strip(),
                "count": len(people),
                "people": people[:params.limit],
            },
            ensure_ascii=False,
        )

    return [
        define_tool(ASK, description="Ask Microsoft 365 Work IQ about the verified Teams user's data using the "
                    "user's current question. Use only when the user explicitly requests integrated Work IQ Ask.",
                    handler=ask, params_type=AskParams, skip_permission=True),
        define_tool(READ, description="Read Work IQ metadata or structured results as the verified Teams requester. "
                    "Use narrow filters and explicit resource paths. Cannot send, share, edit, or delete anything.",
                    handler=read, params_type=ReadParams, skip_permission=True),
        define_tool(
            PEOPLE,
            description=(
                "Search the employee directory with the hired Mol agent user's Work IQ "
                "identity. Use this before Dataverse, evaluation Hub, or list_agents "
                "when the user asks for an employee, coworker, owner, candidate, display "
                "name, email, department, or job title. Pass a name fragment; leave the "
                "query empty only for a short active directory list. This is the only "
                "directory route; never infer 'no match' when this tool fails."
            ),
            handler=search_people,
            params_type=PeopleSearchParams,
            skip_permission=True,
        ),
    ]
