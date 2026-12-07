"""Approved, bounded writes to the evaluation Hub feedback table."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal
from uuid import NAMESPACE_URL, uuid5

import httpx
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel, Field

from .dataverse import Dataverse, odata_literal

logger = logging.getLogger(__name__)

TOOL_NAME = "record_feedback"
_PURPOSES = {
    "改善要望": 1,
    "新機能提案": 2,
    "不具合報告": 3,
    "使い方の相談": 4,
    "その他": 5,
}
_CATEGORIES = {
    "メール対応": 1,
    "予定調整": 2,
    "Teamsチャット": 3,
    "資料作成": 4,
    "Web検索": 5,
    "Dataverse照会": 6,
    "その他": 7,
}


class FeedbackParams(BaseModel):
    marker: str = Field(
        default="", pattern=r"^(?:accept-[0-9a-f]{32}-feedback-intake)?$"
    )
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1_000)
    requirements: str = Field(min_length=1, max_length=2_000)
    purpose: Literal[
        "改善要望",
        "新機能提案",
        "不具合報告",
        "使い方の相談",
        "その他",
    ] = "新機能提案"
    category: Literal[
        "メール対応",
        "予定調整",
        "Teamsチャット",
        "資料作成",
        "Web検索",
        "Dataverse照会",
        "その他",
    ] = "Teamsチャット"


def verified_requester(
    sender_id: str,
    sender_name: str,
    owner_id: str,
    owner_email: str,
) -> tuple[str, str] | None:
    if (
        not sender_id
        or not owner_id
        or sender_id.casefold() != owner_id.casefold()
        or "@" not in owner_email
    ):
        return None
    return sender_name.strip() or owner_email, owner_email.strip()


def feedback_row_id(params: "FeedbackParams", requester_email: str) -> str:
    identity = json.dumps({
        "title": params.title,
        "summary": params.summary,
        "requirements": params.requirements,
        "purpose": params.purpose,
        "category": params.category,
        "requesterEmail": requester_email.casefold(),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(uuid5(NAMESPACE_URL, identity))


def feedback_error_code(error: BaseException) -> str:
    if isinstance(error, httpx.HTTPStatusError) and error.response is not None:
        return f"http-{error.response.status_code}"
    if isinstance(error, ValueError) and "Dataverse choice" in str(error):
        return "dataverse-choice-mismatch"
    return type(error).__name__


def parse_feedback(message: str) -> FeedbackParams | None:
    marker = re.search(r"\baccept-[0-9a-f]{32}-feedback-intake\b", message)
    if not re.search(
        r"承認(?:済み|します|しています|してます|しました)|approved",
        message,
        re.I,
    ):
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
        marker=marker.group() if marker else "",
        title=title,
        summary=summary,
        requirements=requirements,
        purpose=(
            next(
                (
                    value
                    for value in _PURPOSES
                    if re.search(
                        rf"目的(?:は|:|：)?\s*{re.escape(value)}",
                        message,
                    )
                ),
                "新機能提案",
            )
        ),
        category=(
            next(
                (
                    value
                    for value in _CATEGORIES
                    if re.search(
                        rf"カテゴリ(?:は|:|：)?\s*{re.escape(value)}",
                        message,
                    )
                ),
                "Teamsチャット",
            )
        ),
    )


async def record_feedback(
    params: FeedbackParams, *, url: str, prefix: str, requester_name: str, requester_email: str,
) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", prefix):
        raise ValueError("The Dataverse publisher prefix is invalid.")
    if params.purpose not in _PURPOSES or params.category not in _CATEGORIES:
        raise ValueError(
            "The feedback purpose or category is not a Dataverse choice value."
        )
    if not requester_email.strip():
        raise ValueError("The authenticated requester email is required for feedback intake.")
    entity_set = f"{prefix}_aiteammatefeedbacks"
    id_field = f"{prefix}_aiteammatefeedbackid"
    row_id = feedback_row_id(params, requester_email)
    record = {
        id_field: row_id,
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
        select = ",".join((
            id_field, f"{prefix}_name", f"{prefix}_summary",
            f"{prefix}_requirements", f"{prefix}_purpose", f"{prefix}_category",
            f"{prefix}_status", f"{prefix}_requestedbyname",
            f"{prefix}_requestedbyemail",
        ))
        existing = await client.get(
            f"{entity_set}?$filter={prefix}_name eq '{odata_literal(params.title)}'"
            f" and {prefix}_requestedbyemail eq '{odata_literal(requester_email)}'"
            f"&$select={select}&$top=2"
        )
        existing_rows = existing.get("value") if isinstance(existing, dict) else None
        if not isinstance(existing_rows, list):
            raise ValueError("Dataverse feedback lookup returned no verifiable row list.")
        exact = [
            row for row in existing_rows or []
            if row.get(f"{prefix}_name") == params.title
            and row.get(f"{prefix}_summary") == params.summary
            and row.get(f"{prefix}_requirements") == params.requirements
            and row.get(f"{prefix}_purpose") == _PURPOSES[params.purpose]
            and row.get(f"{prefix}_category") == _CATEGORIES[params.category]
            and row.get(f"{prefix}_status") == 1
            and str(row.get(f"{prefix}_requestedbyemail") or "").casefold()
            == requester_email.casefold()
        ]
        if len(exact) > 1:
            raise ValueError("Dataverse already contains duplicate matching feedback rows.")
        if exact:
            return {"id": exact[0][id_field], "title": params.title, "reused": True}

        posted = False
        try:
            try:
                await client.post(entity_set, record)
                posted = True
            except httpx.HTTPError as post_error:
                existing_after_error = await client.get(
                    f"{entity_set}({row_id})?$select={select}"
                )
                if (
                    isinstance(existing_after_error, dict)
                    and existing_after_error.get(id_field) == row_id
                    and existing_after_error.get(f"{prefix}_name") == params.title
                    and existing_after_error.get(f"{prefix}_summary") == params.summary
                    and existing_after_error.get(f"{prefix}_requirements") == params.requirements
                    and existing_after_error.get(f"{prefix}_purpose")
                    == _PURPOSES[params.purpose]
                    and existing_after_error.get(f"{prefix}_category")
                    == _CATEGORIES[params.category]
                    and existing_after_error.get(f"{prefix}_status") == 1
                    and str(
                        existing_after_error.get(f"{prefix}_requestedbyemail") or ""
                    ).casefold() == requester_email.casefold()
                ):
                    return {
                        "id": row_id, "title": params.title, "reused": True,
                    }
                raise post_error
            result = await client.get(f"{entity_set}({row_id})?$select={select}")
            if (
                result.get(id_field) != row_id
                or result.get(f"{prefix}_name") != params.title
                or result.get(f"{prefix}_summary") != params.summary
                or result.get(f"{prefix}_requirements") != params.requirements
                or result.get(f"{prefix}_purpose") != _PURPOSES[params.purpose]
                or result.get(f"{prefix}_category") != _CATEGORIES[params.category]
                or result.get(f"{prefix}_status") != 1
                or str(result.get(f"{prefix}_requestedbyname") or "") != requester_name
                or str(result.get(f"{prefix}_requestedbyemail") or "").casefold()
                != requester_email.casefold()
            ):
                raise ValueError("Dataverse did not read back the exact created feedback row.")
            return {"id": row_id, "title": params.title, "reused": False}
        except (KeyError, TypeError, ValueError, httpx.HTTPError) as error:
            if posted:
                try:
                    await client.delete(entity_set, row_id, ignore_missing=True)
                except httpx.HTTPError as rollback:
                    raise RuntimeError(
                        f"Feedback {row_id} failed verification and cleanup; cleanup is unverified."
                    ) from rollback
            raise error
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
        except (OSError, RuntimeError, ValueError, httpx.HTTPError) as error:
            logger.warning(
                "Feedback write failed: marker=%s code=%s",
                params.marker or "(normal)",
                feedback_error_code(error),
            )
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
