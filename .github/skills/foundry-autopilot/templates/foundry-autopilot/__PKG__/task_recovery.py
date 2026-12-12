"""Verify recent source messages with the hired agent before restoring entrusted requests."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import quote, unquote, urlsplit

import httpx
from copilot import define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel, Field

from .teams_notice import GRAPH_BASE, post_notice, resolve_requester

logger = logging.getLogger(__name__)
RECOVERY_INTENT = re.compile(r"(過去|直近)\s*24\s*時間[\s\S]{0,160}(依頼|タスク)[\s\S]{0,160}(登録|預か|復元|遡|回復)")


class RestoreRequest(BaseModel):
    chat_id: str = Field(min_length=1, max_length=400)
    message_id: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=1000, description="Only the unfinished original request; exclude completed/cancelled/test requests.")
    source_excerpt: str = Field(min_length=5, max_length=500, description="An exact excerpt from the original message, not quoted from another sender.")


async def verified_source(client, token: str, params: RestoreRequest, *, agent: str, tenant: str,
                          domains: set[str], now: datetime | None = None):
    headers = {"Authorization": f"Bearer {token}"}
    path = f"{GRAPH_BASE}/chats/{quote(params.chat_id, safe='')}"
    response = await client.get(
        f"{path}/messages/{quote(params.message_id, safe='')}", headers=headers,
    )
    response.raise_for_status()
    message = response.json()
    owner = ((message.get("from") or {}).get("user") or {}).get("id", "")
    when = datetime.fromisoformat(str(message.get("createdDateTime") or "").replace("Z", "+00:00"))
    now = now or datetime.now(timezone.utc)
    content = (message.get("body") or {}).get("content", "")
    if (message.get("id") != params.message_id or message.get("deletedDateTime")
            or message.get("messageType") != "message" or when.tzinfo is None
            or not now - timedelta(hours=24) <= when <= now
            or owner == agent or not owner
            or not isinstance(content, str) or params.source_excerpt not in content
            or re.search(r"\baccept-[0-9a-f]{32}\b|合成テスト", content)):
        raise ValueError("The original message is not a verifiable non-test request in the past 24 hours.")
    activity = SimpleNamespace(
        type="message", channel_id="msteams", id=params.message_id,
        from_property=SimpleNamespace(aad_object_id=owner),
        conversation=SimpleNamespace(id=params.chat_id, conversation_type="personal"),
    )
    requester = await resolve_requester(client, token, activity, agent, tenant, domains)
    # Descending creation order covers every later message once the source is reached.
    expected = urlsplit(f"{path}/messages")
    url = f"{path}/messages?$top=50&$orderby=createdDateTime%20desc"
    seen: set[str] = set()
    messages = []
    while url:
        parts = urlsplit(url)
        if (url in seen or len(seen) >= 100 or parts.fragment
                or (parts.scheme, parts.netloc, unquote(parts.path))
                != (expected.scheme, expected.netloc, unquote(expected.path))):
            raise ValueError("Recent chat history has an unsafe or incomplete page sequence.")
        seen.add(url)
        history = await client.get(url, headers=headers)
        history.raise_for_status()
        body = history.json()
        rows = body.get("value") if isinstance(body, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Recent chat history returned an invalid message page.")
        messages.extend(rows)
        if any(row.get("id") == params.message_id for row in rows):
            return requester, messages
        url = body.get("@odata.nextLink", "")
        if not isinstance(url, str):
            raise ValueError("Recent chat history returned an invalid continuation.")
    raise ValueError("The original source was not found in the complete recent history.")


def build_recovery_tool(*, client, graph_token, activity, requester_id: str, operator_id: str,
                        agent: str, tenant: str, domains: set[str], zone: str):
    if (not operator_id or requester_id != operator_id
            or not RECOVERY_INTENT.search(activity.text or "")):
        return None

    async def restore_verified(params: RestoreRequest):
        token = await graph_token("https://graph.microsoft.com/.default")
        if not token:
            raise ValueError("The hired agent's delegated verification token is unavailable.")
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as http:
            requester, history = await verified_source(
                http, token, params, agent=agent, tenant=tenant, domains=domains,
            )
            # The caller must review later messages before this mutating operation.
            if not any(row.get("id") == params.message_id for row in history):
                raise ValueError("The source message is not in the complete reviewed history.")
            reference = activity.get_conversation_reference().model_dump(mode="json", by_alias=True, exclude_none=True)
            reference["conversation"] = {"id": params.chat_id, "conversationType": "personal", "tenantId": tenant}
            reference["user"] = {"id": f"8:orgid:{requester.id}", "aadObjectId": requester.id, "name": requester.name}
            task = await client.call(
                "accept", owner_id=requester.id, owner_name=requester.name, source_id=params.message_id,
                goal=params.goal, reference=reference, zone=zone,
            )
            reserved = await client.call("reserve_ack", owner_id=requester.id, task_id=task["id"])
            if not reserved:
                logger.info("Restored task acknowledgement already attempted id=%s", task["id"])
                return json.dumps({"task": task, "acknowledgement": "already_attempted_no_resend"}, ensure_ascii=False)
            text = (
                "依頼を預かったよ 💡\n\n"
                f"「{params.goal}」を、元の依頼にひも付くタスク台帳へ記録して読み戻しました。\n\n"
                "途中で話題が変わっても、進捗と結果はこの会話に返すね。"
                "すでに完了・中止していたら教えてください。新しい送信や共有の承認には広げていません。"
            )
            try:
                await post_notice(http, token, params.chat_id, requester.id, agent, text)
            except (httpx.HTTPError, ValueError):
                logger.exception("Restored task acknowledgement unconfirmed id=%s; no automatic retry", task["id"])
                raise
            await client.call("finish_ack", owner_id=requester.id, task_id=task["id"])
            return json.dumps({"task": task, "acknowledgement": "sent"}, ensure_ascii=False)

    async def restore(params: RestoreRequest, _invocation) -> str | ToolResult:
        try:
            return await restore_verified(params)
        except (httpx.HTTPError, OSError, RuntimeError, ValueError) as error:
            logger.exception("Recent task recovery failed; registration or acknowledgement is unconfirmed")
            reason = str(error) if isinstance(error, (RuntimeError, ValueError)) else type(error).__name__
            if isinstance(error, httpx.HTTPStatusError):
                reason += f" HTTP {error.response.status_code}"
            return ToolResult(
                result_type="failure", error="task-recovery-unconfirmed",
                text_result_for_llm=f"Restoration is unconfirmed: {reason}. "
                "Do not claim success or resend an acknowledgement. Review this failure before retrying.",
            )

    return define_tool(
        "restore_recent_entrusted_task",
        description=(
            "After the authorized owner explicitly asks to restore past-24-hour requests, verify one original private Teams "
            "message using the hired agent's own Graph identity, persist its unfinished goal, then acknowledge once in the "
            "original chat. First use available Work IQ read tools to review the COMPLETE source chat including later "
            "completion/cancellation/replies; never restore completed, cancelled, ambiguous or synthetic work. "
            "The Graph read is independent source/recipient integrity verification, not a bypass for Work IQ policy refusal. "
            "No original task execution is performed by this tool."
        ),
        handler=restore, params_type=RestoreRequest, skip_permission=True,
    )
