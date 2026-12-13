"""Use Work IQ with the hired agent identity."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import httpx
import httpx2
from azure.core.exceptions import ClientAuthenticationError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, Field

from .teams_notice import GRAPH_BASE, AgentChatError, verify_private_agent_chat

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
    direct_reports: bool = Field(
        default=False, description="List all direct reports of the manager specified by full name or UPN.",
    )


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
    return directory_people(rows[0].get("data") or {})


def directory_people(data: dict, *, strict: bool = False) -> list[dict[str, Any]]:
    values = data.get("value")
    if not isinstance(values, list):
        raise WorkIQFailure(
            "people-search-shape",
            "Work IQ returned an unexpected employee-directory shape.",
        )
    people = []
    seen = set()
    for value in values:
        if strict:
            if not isinstance(value, dict):
                raise WorkIQFailure("reports-shape", "The direct report directory returned an invalid entry.")
            if value.get("@odata.type") == "#microsoft.graph.orgContact":
                continue
            if not isinstance(value.get("accountEnabled"), bool) or value.get("userType") not in {"Member", "Guest"}:
                raise WorkIQFailure("reports-fields", "Could not verify whether the direct reports are active members.")
        if not isinstance(value, dict):
            continue
        name = str(value.get("displayName") or "").strip()
        if strict and value["accountEnabled"] and value["userType"] == "Member" and not name:
            raise WorkIQFailure("reports-fields", "An active member has no readable directory name.")
        if (
            not name
            or value.get("accountEnabled") is not True
            or value.get("userType") != "Member"
        ):
            continue
        person_id = str(value.get("id") or "")
        if strict:
            try:
                person_id = str(UUID(person_id))
            except ValueError as error:
                raise WorkIQFailure("reports-shape", "An active member has no valid directory ID.") from error
            if person_id in seen:
                continue
            seen.add(person_id)
        people.append({
            "id": person_id,
            "displayName": name,
            "mail": str(value.get("mail") or ""),
            "userPrincipalName": str(value.get("userPrincipalName") or ""),
            "jobTitle": str(value.get("jobTitle") or ""),
            "department": str(value.get("department") or ""),
            "officeLocation": str(value.get("officeLocation") or ""),
        })
    return people


def exact_manager(people: list[dict], query: str) -> dict:
    name = query.strip().casefold()
    matches = [
        person for person in people
        if name and any(str(person.get(field) or "").casefold() == name
                        for field in ("displayName", "userPrincipalName", "mail"))
    ]
    if len(matches) != 1:
        raise WorkIQFailure("manager-unresolved", "Specify one manager by exact full name or work email.")
    UUID(matches[0]["id"])
    return matches[0]


async def graph_directory_pages(client, token: str, path: str) -> list[dict]:
    url = GRAPH_BASE + path
    expected = urlsplit(url)
    seen = set()
    values = []
    while url:
        parts = urlsplit(url)
        if (url in seen or len(seen) >= 100 or parts.fragment
                or (parts.scheme, parts.netloc, parts.path) != (expected.scheme, expected.netloc, expected.path)):
            raise WorkIQFailure("reports-pagination", "The directory did not return a safe, complete page sequence.")
        seen.add(url)
        response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        body = response.json()
        rows = body.get("value") if isinstance(body, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise WorkIQFailure("reports-shape", "The directory returned an invalid page.")
        values.extend(rows)
        url = body.get("@odata.nextLink", "")
        if not isinstance(url, str):
            raise WorkIQFailure("reports-pagination", "The directory returned an invalid continuation.")
    return values


async def search_internal_people(
    token: str, agent: str, query: str, limit: int, *, require_complete: bool = False,
    direct_reports: bool = False, include_manager: bool = False,
) -> list[dict]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx2.Timeout(60.0),
        follow_redirects=False,
    ) as client:
        async with streamable_http_client(
            WORK_IQ_ENDPOINT, http_client=client, terminate_on_close=False,
        ) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                identity = await session.call_tool("fetch", {"entityUrls": ["/me?$select=id"]})
                identities = (identity.structured_content or {}).get("results") if not identity.is_error else None
                if (not isinstance(identities, list) or len(identities) != 1
                        or identities[0].get("statusCode") != 200
                        or str((identities[0].get("data") or {}).get("id") or "").casefold() != agent.casefold()):
                    raise WorkIQFailure("workiq-agent-identity", "Work IQ did not verify the hired agent identity.")
                result = await session.call_tool("fetch", {"entityUrls": [people_search_path(query, limit)]})
                rows = (result.structured_content or {}).get("results") if not result.is_error else None
                people = people_result(result)
                if direct_reports:
                    if (rows[0].get("data") or {}).get("@odata.nextLink"):
                        raise WorkIQFailure("reports-workiq-incomplete", "Work IQ returned a partial manager lookup.")
                    manager = exact_manager(people, query)
                    path = f"/users/{manager['id']}/directReports?{urlencode({'$select': DIRECTORY_FIELDS})}"
                    result = await session.call_tool("fetch", {"entityUrls": [path]})
                    reports = (result.structured_content or {}).get("results") if not result.is_error else None
                    if not isinstance(reports, list) or len(reports) != 1 or reports[0].get("statusCode") != 200:
                        status = (reports or [{}])[0].get("statusCode")
                        code = "reports-workiq-unsupported" if status in {405, 501} else "reports-workiq-failed"
                        raise WorkIQFailure(code, "Work IQ did not complete the directReports lookup.")
                    data = reports[0].get("data") or {}
                    if data.get("@odata.nextLink"):
                        raise WorkIQFailure("reports-workiq-incomplete", "Work IQ returned a partial directReports lookup.")
                    result = directory_people(data, strict=True)
                    if include_manager:
                        result.insert(0, manager)
                    return result
                if require_complete and rows and (rows[0].get("data") or {}).get("@odata.nextLink"):
                    if len(people) <= 1:
                        raise WorkIQFailure("people-search-ambiguous", "Search for a more specific name.")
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
                route = "workiq"
                try:
                    if not token:
                        raise WorkIQFailure(
                            "workiq-token-unavailable",
                            "Work IQ delegated access is not available for the hired agent user.",
                        )
                    people = await search_internal_people(
                        token, agent, params.query, 25 if params.direct_reports else params.limit,
                        direct_reports=params.direct_reports,
                    )
                except (httpx.RequestError, httpx2.RequestError, WorkIQFailure, ExceptionGroup) as error:
                    if not params.direct_reports or (
                        isinstance(error, WorkIQFailure) and error.code not in {
                            "reports-workiq-incomplete", "reports-workiq-unsupported", "reports-fields", "reports-shape",
                        }
                    ) or (isinstance(error, ExceptionGroup) and error.split(
                        (httpx.RequestError, httpx2.RequestError)
                    )[1] is not None):
                        raise
                    route = "graph"
                    logger.info("Direct reports: using hired-agent Graph after incomplete Work IQ lookup")
                    query = params.query.strip().replace("'", "''")
                    if not query:
                        raise WorkIQFailure("manager-unresolved", "Specify the manager's full name or work email.")
                    query_string = urlencode({
                        "$filter": f"displayName eq '{query}' or userPrincipalName eq '{query}' or mail eq '{query}'",
                        "$select": DIRECTORY_FIELDS,
                    })
                    matches = await graph_directory_pages(identity_client, graph, f"/users?{query_string}")
                    manager = exact_manager(directory_people({"value": matches}, strict=True), params.query)
                    rows = await graph_directory_pages(
                        identity_client, graph,
                        f"/users/{manager['id']}/directReports?{urlencode({'$select': DIRECTORY_FIELDS})}",
                    )
                    people = directory_people({"value": rows}, strict=True)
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
                    (str(error) if isinstance(error, (WorkIQFailure, AgentChatError)) else
                     f"Directory request failed (HTTP {error.response.status_code})."
                     if isinstance(error, httpx.HTTPStatusError) else "Directory request failed.")
                    + " Do not claim that the employee is absent; the directory lookup was not completed."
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
                "Work IQ people evidence: %s version=%s route=%s "
                "queryHash=%s count=%d outcome=verified",
                people_match[1],
                version,
                route,
                hashlib.sha256(params.query.strip().casefold().encode()).hexdigest(),
                len(people),
            )
        return json.dumps(
            {
                "route": route,
                "identity": "hired-agent-user",
                "query": params.query.strip(),
                "count": len(people),
                "people": people if params.direct_reports else people[:params.limit],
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
                "query empty only for a short active directory list. For direct reports "
                "(not Teams membership), set direct_reports=true and pass the manager's full "
                "name or work email. Only this relationship lookup may use hired-agent Graph "
                "if Work IQ is incomplete or unsupported. This is read-only and does not "
                "authorize distribution. Never infer 'no match' when the tool fails."
            ),
            handler=search_people,
            params_type=PeopleSearchParams,
            skip_permission=True,
        ),
    ]
