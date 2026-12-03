"""Approved, bounded writes to the evaluation Hub feedback table."""

from __future__ import annotations

import re
from typing import Any

import httpx
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel, Field

from .dataverse import Dataverse, odata_literal

TOOL_NAME = "record_feedback"
_PURPOSES = {"新機能提案": 2}
_CATEGORIES = {"Teamsチャット": 3}


class FeedbackParams(BaseModel):
    marker: str = Field(pattern=r"^accept-[0-9a-f]{32}-feedback-intake$")
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1_000)
    requirements: str = Field(min_length=1, max_length=2_000)
    purpose: str = "新機能提案"
    category: str = "Teamsチャット"


def parse_feedback(message: str) -> FeedbackParams | None:
    marker = re.search(r"\baccept-[0-9a-f]{32}-feedback-intake\b", message)
    if not marker or not re.search(r"承認済み|承認します|approved", message, re.I):
        return None

    def quoted(label: str) -> str | None:
        match = re.search(rf"{label}[「『]([^」』]+)[」』]", message)
        return match.group(1).strip() if match else None

    title = quoted("タイトル")
    summary = quoted("概要")
    requirements = quoted("要件")
    if not title or not summary or not requirements:
        return None
    return FeedbackParams(
        marker=marker.group(),
        title=title,
        summary=summary,
        requirements=requirements,
        purpose="新機能提案" if "新機能提案" in message else "新機能提案",
        category="Teamsチャット" if "Teamsチャット" in message else "Teamsチャット",
    )


async def record_feedback(
    params: FeedbackParams, *, url: str, prefix: str, requester_name: str, requester_email: str,
) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", prefix):
        raise ValueError("The Dataverse publisher prefix is invalid.")
    if params.purpose not in _PURPOSES or params.category not in _CATEGORIES:
        raise ValueError("The feedback purpose or category is not supported.")
    entity_set = f"{prefix}_aiteammatefeedbacks"
    id_field = f"{prefix}_aiteammatefeedbackid"
    record = {
        f"{prefix}_name": params.title,
        f"{prefix}_summary": params.summary,
        f"{prefix}_requirements": params.requirements,
        f"{prefix}_purpose": _PURPOSES[params.purpose],
        f"{prefix}_category": _CATEGORIES[params.category],
        f"{prefix}_status": 1,
        f"{prefix}_requestedbyname": requester_name,
        f"{prefix}_requestedbyemail": requester_email,
    }
    client = Dataverse(url)
    try:
        await client.post(entity_set, record)
        result = await client.get(
            f"{entity_set}?$filter=contains({prefix}_name,"
            f"'{odata_literal(params.marker)}')&$select={id_field},{prefix}_name,"
            f"{prefix}_summary,{prefix}_requirements,{prefix}_purpose,"
            f"{prefix}_category,{prefix}_status,{prefix}_requestedbyemail&$top=2"
        )
        rows = result.get("value") if isinstance(result, dict) else None
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or rows[0].get(f"{prefix}_name") != params.title
            or rows[0].get(f"{prefix}_summary") != params.summary
            or str(rows[0].get(f"{prefix}_requestedbyemail") or "").casefold()
            != requester_email.casefold()
        ):
            raise ValueError("Dataverse did not read back exactly one matching feedback row.")
        return {"id": rows[0][id_field], "title": params.title}
    finally:
        await client.close()


def build_feedback_tool(
    *, url: str, prefix: str, requester_name: str, requester_email: str,
) -> Tool:
    async def handler(params: FeedbackParams, _invocation) -> str | ToolResult:
        try:
            result = await record_feedback(
                params, url=url, prefix=prefix, requester_name=requester_name,
                requester_email=requester_email,
            )
            return f"Recorded one feedback row after approval: {result['title']}."
        except (OSError, ValueError, httpx.HTTPError) as error:
            return ToolResult(
                text_result_for_llm="The approved feedback could not be created and read back.",
                result_type="failure",
                error=f"feedback-write-failed: {type(error).__name__}",
            )

    return define_tool(
        TOOL_NAME,
        description=(
            "Create and read back one approved AI teammate feedback row in the configured evaluation Hub. "
            "Use only for a current request that contains an explicit approval and the exact title, summary, "
            "requirements, purpose and category."
        ),
        handler=handler,
        params_type=FeedbackParams,
    )
