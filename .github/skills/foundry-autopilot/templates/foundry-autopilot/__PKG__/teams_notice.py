"""Post an explicitly requested notice to the existing agent/owner Teams chat."""

from __future__ import annotations

import logging
import re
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


def notice_text(message: str) -> str | None:
    match = re.search(r"^[ \t]*別投稿[：:][ \t]*「([^「」\r\n]{1,1024})」[ \t]*\Z",
                      message.strip(), re.M)
    return match[1] if match else None


async def verify_private_agent_chat(client, token: str, chat_id: str, owner: str, agent: str = "") -> None:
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
    url = f"{GRAPH_BASE}/chats/{quote(chat_id, safe='')}"
    chat = await client.get(url, headers=headers)
    chat.raise_for_status()
    roster = await client.get(f"{url}/members", headers=headers)
    roster.raise_for_status()
    state, info = roster.json(), chat.json()
    members = state.get("value") if isinstance(state, dict) else None
    if (not isinstance(info, dict) or info.get("chatType") != "oneOnOne"
            or not isinstance(members, list) or len(members) != 2 or state.get("@odata.nextLink")
            or not all(isinstance(member, dict) for member in members)
            or {member.get("userId") for member in members} != {owner, agent_user}):
        raise AgentChatError("private-chat", "This tool is restricted to the verified existing developer/agent chat.")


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
