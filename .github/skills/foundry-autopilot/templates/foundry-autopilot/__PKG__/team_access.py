"""Fail-closed team membership check for internal information access."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Awaitable, Callable
from typing import Optional
from uuid import UUID

import httpx

from .work_iq_tools import (
    DIRECTORY_FIELDS,
    GRAPH_SCOPE,
    WORK_IQ_SCOPE,
    WorkIQFailure,
    directory_people,
    exact_manager,
    graph_directory_pages,
    search_internal_people,
)

logger = logging.getLogger(__name__)
TokenProvider = Callable[[str], Awaitable[Optional[str]]]


async def requester_has_team_access(
    requester_id: str,
    *,
    agent_id: str,
    token_provider: TokenProvider,
) -> bool:
    """Grant information access only after Work IQ verifies the configured manager's team."""
    try:
        UUID(requester_id)
        UUID(agent_id)
    except (ValueError, TypeError, AttributeError):
        return False

    try:
        members = await manager_team_members(agent_id=agent_id, token_provider=token_provider)
    except WorkIQFailure as error:
        if error.code not in {"manager-unconfigured", "workiq-token", "reports-graph-token"}:
            raise
        logger.warning("Team information access is unavailable: %s", error.code)
        return False
    member_ids = {str(person.get("id") or "").casefold() for person in members}
    return requester_id.casefold() in member_ids


async def manager_team_members(*, agent_id: str, token_provider: TokenProvider) -> list[dict]:
    """Return the configured manager and complete active direct reports, or fail closed."""
    UUID(agent_id)
    manager_query = (os.getenv("TEAM_SHARING_MANAGER_QUERY") or "").strip()
    if not manager_query or len(manager_query) > 80 or not re.fullmatch(r"[^\"\\\r\n]+", manager_query):
        raise WorkIQFailure("manager-unconfigured", "The manager query is missing or invalid.")

    work_iq_token = await token_provider(WORK_IQ_SCOPE)
    if not work_iq_token:
        raise WorkIQFailure("workiq-token", "The hired-agent Work IQ token is unavailable.")

    try:
        members = await search_internal_people(
            work_iq_token,
            agent_id,
            manager_query,
            25,
            direct_reports=True,
            include_manager=True,
        )
    except WorkIQFailure as error:
        if error.code != "reports-workiq-unsupported":
            raise
        managers = await search_internal_people(
            work_iq_token, agent_id, manager_query, 25, require_complete=True,
        )
        manager = exact_manager(managers, manager_query)
        graph_token = await token_provider(GRAPH_SCOPE)
        if not graph_token:
            raise WorkIQFailure("reports-graph-token", "The hired-agent Graph token is unavailable.")
        path = f"/users/{manager['id']}/directReports?$select={DIRECTORY_FIELDS}"
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            rows = await graph_directory_pages(client, graph_token, path)
        members = directory_people({"value": rows}, strict=True)
        members.insert(0, manager)
    return members
