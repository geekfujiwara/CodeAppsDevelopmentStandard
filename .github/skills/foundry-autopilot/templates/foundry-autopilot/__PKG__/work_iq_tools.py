"""Use Work IQ with the hired agent identity."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from typing import Any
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
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
WORK_IQ_SCOPE = "api://workiq.svc.cloud.microsoft/.default"
WORK_IQ_ENDPOINT = "https://workiq.svc.cloud.microsoft/mcp"
PEOPLE = "search_company_people"
_people_marker = re.compile(
    r"(accept-[0-9a-f]{32}-workiq-people)"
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
    *, context, owner: str, agent: str,
    graph_token: Callable[[str], Awaitable[str | None]],
) -> list[Tool]:
    activity = context.activity
    sender = getattr(activity.from_property, "aad_object_id", None)
    chat_id = getattr(activity.conversation, "id", None)
    question = (activity.text or "").strip()
    if not (activity.type == "message" and str(activity.channel_id).startswith("msteams")
            and owner and sender == owner and chat_id and activity.id and question):
        return []
    people_match = _people_marker.search(question)
    version = os.getenv("FOUNDRY_AGENT_VERSION", "")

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
        define_tool(
            PEOPLE,
            description=(
                "Search the employee directory with the hired agent user's Work IQ "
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
