"""Verify a requester and post an explicitly requested Teams notice."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx
from copilot import define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel

from .reactions import GRAPH_BASE

logger = logging.getLogger(__name__)
TOOL_NAME = "post_requester_notice"


class NoticeParams(BaseModel):
    pass


class AgentChatError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Requester:
    id: str
    name: str
    email: str


async def resolve_requester(client, token: str, activity, agent: str, tenant: str, domains: set[str],
                            *, redeemed_owner_id: str = "") -> Requester:
    caller = redeemed_owner_id or getattr(getattr(activity, "from_property", None), "aad_object_id", "") or ""
    conversation = getattr(activity, "conversation", None)
    chat_id = getattr(conversation, "id", "") or ""
    kind = str(getattr(conversation, "conversation_type", "") or "").casefold()
    if (getattr(activity, "type", None) != ("event" if redeemed_owner_id else "message")
            or not str(getattr(activity, "channel_id", "") or "").startswith("msteams")
            or kind not in {"personal", "oneonone"}
            or not re.fullmatch(r"[0-9a-fA-F-]{36}", caller)
            or not re.fullmatch(r"[0-9a-fA-F-]{36}", agent)
            or not re.fullmatch(r"[0-9a-fA-F-]{36}", tenant)
            or not chat_id or not getattr(activity, "id", "") or not domains):
        raise AgentChatError("requester-context", "A verified private Teams requester is required.")
    members = await verify_private_agent_chat(client, token, chat_id, caller, agent)
    profile = next(member for member in members if member.get("userId") == caller)
    email = str(profile.get("email") or "").strip().casefold()
    roles = profile.get("roles")
    if (str(profile.get("tenantId") or "").casefold() != tenant.casefold()
            or not isinstance(roles, list)
            or any(role not in ("owner", "member") for role in roles)
            or not re.fullmatch(r"[^@\s]+@[^@\s]+", email)
            or email.rpartition("@")[2] not in domains):
        raise AgentChatError("requester-not-internal", "The requester is not a verified internal member.")
    return Requester(caller, str(profile.get("displayName") or email).strip(), email)


def is_private_routine_origin(activity, record: dict) -> bool:
    reference = record.get("reference") or {}
    conversation = reference.get("conversation") or {}
    origin = getattr(activity, "conversation", None)
    owner = record.get("owner_id")
    return bool(
        getattr(activity, "type", None) == "event"
        and str(getattr(activity, "channel_id", "") or "").startswith("msteams")
        and owner and owner == (reference.get("user") or {}).get("aadObjectId")
        and (reference.get("user") or {}).get("id")
        and conversation.get("id") and conversation["id"] == getattr(origin, "id", None)
        and str(conversation.get("conversationType") or "").casefold() in {"personal", "oneonone"}
        and str(getattr(origin, "conversation_type", None) or "").casefold() in {"personal", "oneonone"}
        and not getattr(origin, "is_group", False)
    )


async def read_verified_history(client, token: str, activity, requester: Requester, agent: str,
                                *, source_id: str = "") -> tuple[list[dict[str, str]], str]:
    import html
    from datetime import datetime, timezone
    from .meeting_graph import moment

    url = f"{GRAPH_BASE}/chats/{quote(activity.conversation.id, safe='')}/messages"
    headers = {"Authorization": f"Bearer {token}"}
    cutoff = getattr(activity, "timestamp", None) or datetime.now(timezone.utc)
    response = await client.get(url, headers=headers, params={"$top": 12, "$orderby": "createdDateTime desc"})
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Teams did not return verifiable conversation context.")
    if source_id and all(row.get("id") != source_id for row in rows):
        original = await client.get(f"{url}/{quote(source_id, safe='')}", headers=headers)
        if original.status_code != 404:
            original.raise_for_status()
            source = original.json()
            if not isinstance(source, dict) or source.get("id") != source_id:
                raise ValueError("Teams did not verify the original task message.")
            if ((source.get("from") or {}).get("user") or {}).get("id") == requester.id:
                rows = [*rows, source]
    history = []
    last_message = ""
    for row in reversed(rows):
        sender = ((row.get("from") or {}).get("user") or {}).get("id")
        if (sender not in {requester.id, agent} or row.get("deletedDateTime") or row.get("id") == activity.id
                or not row.get("createdDateTime") or moment(row["createdDateTime"]) >= cutoff):
            continue
        body = (row.get("body") or {}).get("content", "")
        if isinstance(body, str):
            item = {"role": "user" if sender == requester.id else "assistant",
                    "content": html.unescape(re.sub(r"<[^>]*>", "", body))[:8000]}
            if isinstance(row.get("id"), str) and not row.get("lastEditedDateTime") and not row.get("attachments"):
                item.update(message_id=row["id"], sent_at=row["createdDateTime"])
                from .public_url import public_html_links

                links = public_html_links(body)
                if links:
                    item["public_urls"] = "\n".join(sorted(links))
            history.append(item)
            last_message = str(row.get("id") or "") if sender != requester.id else ""
    return history, last_message


def notice_text(message: str) -> str | None:
    match = re.search(r"^[ \t]*別投稿[：:][ \t]*「([^「」\r\n]{1,1024})」[ \t]*\Z",
                      message.strip(), re.M)
    return match[1] if match else None


async def verify_private_agent_chat(client, token: str, chat_id: str, owner: str, agent: str = "") -> list[dict]:
    headers = {"Authorization": f"Bearer {token}"}
    me_url = f"{GRAPH_BASE}/me" if agent else "https://graph.microsoft.com/beta/me"
    fields = "id" if agent else "id,identityParentId"
    me = await client.get(me_url, params={"$select": fields}, headers=headers)
    me.raise_for_status()
    identity = me.json()
    agent_user = identity.get("id") if isinstance(identity, dict) else None
    if (not isinstance(agent_user, str) or not agent_user or agent_user == owner
            or (agent_user != agent if agent else not identity.get("identityParentId"))):
        raise AgentChatError("agent-identity", "This tool requires the hired agent user's delegated token.")
    kind, members = await read_chat_roster(client, token, chat_id, match_id=False)
    if kind != "oneOnOne" or len(members) != 2 or {m.get("userId") for m in members} != {owner, agent_user}:
        raise AgentChatError("private-chat", "This tool is restricted to the verified existing developer/agent chat.")
    return members


async def read_chat_roster(
    client, token: str, chat_id: str, *, match_id: bool = True,
) -> tuple[str, list[dict]]:
    headers = {"Authorization": f"Bearer {token}"}
    url = f"{GRAPH_BASE}/chats/{quote(chat_id, safe='')}"
    chat = await client.get(url, headers=headers)
    chat.raise_for_status()
    roster = await client.get(f"{url}/members", headers=headers)
    roster.raise_for_status()
    state, info = roster.json(), chat.json()
    members = state.get("value") if isinstance(state, dict) else None
    if (not isinstance(info, dict) or (match_id and info.get("id") != chat_id)
            or not isinstance(info.get("chatType"), str)
            or not isinstance(members, list) or state.get("@odata.nextLink")
            or not all(isinstance(member, dict) for member in members)):
        raise AgentChatError("private-chat", "Graph did not return a verifiable complete chat roster.")
    return info["chatType"], members


async def post_notice(client, token: str, chat_id: str, owner: str, agent: str, text: str) -> None:
    await verify_private_agent_chat(client, token, chat_id, owner, agent)
    url = f"{GRAPH_BASE}/chats/{quote(chat_id, safe='')}"
    headers = {"Authorization": f"Bearer {token}"}
    posted = await client.post(f"{url}/messages", headers=headers,
                               json={"body": {"contentType": "text", "content": text}})
    posted.raise_for_status()
    if posted.status_code != 201 or not posted.json().get("id"):
        raise ValueError("Graph did not confirm the posting. Do not retry automatically.")


def build_requester_notice(*, context, graph_token, owner: str, agent: str):
    activity = context.activity
    chat_id = getattr(activity.conversation, "id", None)
    caller = getattr(activity.from_property, "aad_object_id", None)
    text = notice_text(activity.text or "")
    if not (activity.type == "message" and str(activity.channel_id).startswith("msteams")
            and owner and caller == owner and agent and owner != agent and chat_id and activity.id and text):
        return None
    attempted = False

    async def send(_params: NoticeParams, _invocation) -> str | ToolResult:
        nonlocal attempted
        if attempted:
            return ToolResult(text_result_for_llm="The separate post has already been attempted. Do not retry.",
                              result_type="failure", error="duplicate notice attempt")
        attempted = True
        try:
            token = await graph_token("https://graph.microsoft.com/.default")
            if not token:
                raise ValueError("No delegated Teams token for the hired agent user.")
            async with httpx.AsyncClient(timeout=20) as client:
                await post_notice(client, token, chat_id, owner, agent, text)
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("Requester Teams notice did not complete: %s", error)
            return ToolResult(text_result_for_llm="The separate Teams post could not be verified. Report the failure.",
                              result_type="failure", error="Teams notice failed")
        return "Sent the exact approved separate post. Confirm briefly without quoting the post."

    return define_tool(
        TOOL_NAME,
        description="Send a separate Teams post containing exactly the text the verified requester just quoted. "
                    "Use only when the requester explicitly asked for a separate post, not for normal replies.",
        handler=send, params_type=NoticeParams, skip_permission=True,
    )
