"""Meeting operations using the hired agent's delegated credentials."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable
from urllib.parse import quote

import httpx2
from mcp.shared.exceptions import MCPError

from .calendar_availability import graph_utc
from . import semantic_intent
from .calendar_writes import CalendarWriteBlocked, same_graph_time, work_iq_payload
from .outbound_formatting import teams_text_body
from .reactions import GRAPH_BASE
from .teams_notice import AgentChatError, Requester

INTERVAL = timedelta(minutes=5)
logger = logging.getLogger(__name__)
TRANSIENT_READ_ERRORS = {"workiq-transport", "workiq-http-429", "workiq-http-502",
                         "workiq-http-503", "workiq-http-504"}


def moment(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Meeting timestamp lacks a timezone.")
    return parsed.astimezone(timezone.utc)


class MeetingGraph:
    def __init__(self, client, agent: str, tenant: str, work_iq_token: str,
                 *, teams_write_token: str | None = None) -> None:
        self.client, self.agent, self.tenant = client, agent, tenant
        self.work_iq_token = work_iq_token
        self.teams_write_token = teams_write_token
        self.graph_assist = teams_write_token is not None

    async def work_iq(self, tool: str, arguments: dict) -> dict:
        try:
            return await work_iq_payload(self.work_iq_token, self.agent, tool, arguments)
        except BaseExceptionGroup as errors:
            if errors.subgroup(lambda error: not isinstance(
                error, (BaseExceptionGroup, MCPError, httpx2.HTTPError, TimeoutError)
            )):
                raise
            raise CalendarWriteBlocked("workiq-transport", "Work IQ transport failed.") from None

    async def work_iq_entity(self, tool: str, path_key: str, path: str, body: dict, expected: int) -> dict:
        result = await self.work_iq(tool, {path_key: path, "jsonBody": json.dumps(body, ensure_ascii=False)})
        if result.get("statusCode") != expected or not isinstance(result.get("data"), dict):
            raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ did not confirm the requested operation.")
        return result["data"]

    async def work_iq_fetch(self, path: str) -> dict:
        for attempt in range(3):
            try:
                result = await self.work_iq("fetch", {"entityUrls": [path]})
                rows = result.get("results")
                if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                    raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ returned no exact read result.")
                status = rows[0].get("statusCode")
                if type(status) is int and status >= 400:
                    raise CalendarWriteBlocked(f"workiq-http-{status}", "Work IQ rejected the exact read.")
                if status != 200 or not isinstance(rows[0].get("data"), dict):
                    raise CalendarWriteBlocked("workiq-invalid-result", "Work IQ did not confirm the exact read.")
                return rows[0]["data"]
            except CalendarWriteBlocked as error:
                if error.code not in TRANSIENT_READ_ERRORS or attempt == 2:
                    raise
                logger.warning("Work IQ read temporarily failed: outcome=%s attempt=%s", error.code, attempt + 1)
                await asyncio.sleep(attempt + 1)
        raise RuntimeError("Work IQ read retry loop ended unexpectedly.")

    async def verify_chat(self, chat: str, participant: str) -> list[dict]:
        identity = await self.work_iq_fetch("/me?$select=id")
        path = f"/chats/{quote(chat, safe='')}"
        info = await self.work_iq_fetch(path)
        roster = await self.work_iq_fetch(f"{path}/members")
        members = roster.get("value")
        if (str(identity.get("id") or "").casefold() != self.agent.casefold() or self.agent == participant
                or info.get("id") != chat or info.get("chatType") != "oneOnOne"
                or not isinstance(members, list) or roster.get("@odata.nextLink")
                or not all(isinstance(member, dict) for member in members) or len(members) != 2
                or {member.get("userId") for member in members} != {self.agent, participant}
                or any(str(member.get("tenantId") or "").casefold() != self.tenant.casefold()
                       or not isinstance(member.get("roles"), list)
                       or not set(member["roles"]) <= {"owner", "member"} for member in members)):
            raise ValueError("The agent identity or internal one-on-one chat was not verified.")
        return members

    async def requester(self, activity, domains: set[str]) -> Requester:
        caller = getattr(getattr(activity, "from_property", None), "aad_object_id", "") or ""
        conversation = getattr(activity, "conversation", None)
        chat = getattr(conversation, "id", "") or ""
        kind = str(getattr(conversation, "conversation_type", "") or "").casefold()
        if (getattr(activity, "type", None) != "message"
                or not str(getattr(activity, "channel_id", "") or "").startswith("msteams")
                or kind not in {"personal", "oneonone"}
                or not all(re.fullmatch(r"[0-9a-fA-F-]{36}", value) for value in (caller, self.agent, self.tenant))
                or not chat or not getattr(activity, "id", "") or not domains):
            raise AgentChatError("requester-context", "A verified private Teams requester is required.")
        members = await self.verify_chat(chat, caller)
        profile = next(member for member in members if member.get("userId") == caller)
        email = str(profile.get("email") or "").strip().casefold()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", email) or email.rpartition("@")[2] not in domains:
            raise AgentChatError("requester-not-internal", "The requester is not a verified internal member.")
        return Requester(caller, str(profile.get("displayName") or email).strip(), email)

    async def free(self, addresses: list[str], start: datetime, end: datetime) -> str:
        count, remainder = divmod(end - start, INTERVAL)
        if len(set(addresses)) != 2 or not count or remainder or end - start > timedelta(days=1):
            raise ValueError("Free/busy requires two distinct mailboxes and a five-minute aligned period.")
        body = {
            "schedules": addresses, "startTime": graph_utc(start), "endTime": graph_utc(end),
            "availabilityViewInterval": int(INTERVAL.total_seconds() / 60),
        }
        path = "/me/calendar/getSchedule"
        data = await self.work_iq_entity("do_action", "actionUrl", path, body, 200)
        rows = data.get("value")
        if not isinstance(rows, list) or len(rows) != 2:
            raise ValueError("Exchange did not return both mailboxes.")
        views = {}
        for row in rows:
            address, view = row.get("scheduleId", "").casefold(), row.get("availabilityView")
            if (address not in addresses or address in views or row.get("error")
                    or not isinstance(view, str) or not re.fullmatch(rf"[0-4]{{{count}}}", view)):
                raise ValueError("Exchange did not return complete, usable free/busy.")
            views[address] = view
        return "".join("0" if left == right == "0" else "1" for left, right in zip(*views.values()))

    async def store_material(self, request_id: str, index: int, data: bytes, content_type: str) -> str:
        raise ValueError("Meeting materials are unavailable on the verified Work IQ route.")

    async def create_teams_entity(self, path: str, body: dict) -> dict:
        if self.teams_write_token is None:
            return await self.work_iq_entity("create_entity", "parentUrl", path, body, 201)
        response = await self.client.post(
            f"{GRAPH_BASE}{path}", headers={"Authorization": f"Bearer {self.teams_write_token}"}, json=body,
        )
        response.raise_for_status()
        if response.status_code != 201 or not isinstance(data := response.json(), dict):
            raise ValueError("Graph did not confirm the requested Teams write.")
        return data

    async def ask(
        self, row: dict, text: str, *, before_post: Callable[[str], Awaitable[None]] | None = None,
        link: tuple[str, str] | None = None,
    ) -> tuple[str, str, datetime]:
        if self.teams_write_token is not None:
            response = await self.client.get(
                f"{GRAPH_BASE}/me", params={"$select": "id"},
                headers={"Authorization": f"Bearer {self.teams_write_token}"},
            )
            response.raise_for_status()
            identity = response.json()
            if not isinstance(identity, dict) or identity.get("id") != self.agent:
                raise AgentChatError("agent-identity", "Graph requires the hired agent user's delegated token.")
        chat = await self.create_teams_entity("/chats", {
            "chatType": "oneOnOne",
            "members": [{
                "@odata.type": "#microsoft.graph.aadUserConversationMember",
                "roles": ["owner"], "user@odata.bind": f"{GRAPH_BASE}/users('{user}')",
            } for user in (self.agent, row["participant"])],
        })
        chat_id = chat.get("id")
        if not isinstance(chat_id, str) or chat_id in {"", ".", ".."}:
            raise ValueError("Teams did not confirm the chat ID.")
        await self.verify_chat(chat_id, row["participant"])
        if before_post is not None:
            await before_post(chat_id)
        message_id, sent_at = (await self.post_chat_message(chat_id, text) if link is None
                               else await self.post_chat_message(chat_id, text, link=link))
        return chat_id, message_id, sent_at

    async def post_chat_message(self, chat_id: str, text: str, *, link: tuple[str, str] | None = None) -> tuple[str, datetime]:
        message = await self.create_teams_entity(f"/chats/{quote(chat_id, safe='')}/messages", {
            "body": teams_text_body(text, link=link),
        })
        sender = ((message.get("from") or {}).get("user") or {}).get("id")
        if (not isinstance(message.get("id"), str) or not message["id"] or sender != self.agent
                or not isinstance(message.get("createdDateTime"), str)):
            raise ValueError("Teams did not confirm the message ID and sent time.")
        return message["id"], moment(message["createdDateTime"])

    async def replies(self, row: dict) -> set[int | None]:
        """Find replies after the verified probe; any unrecognized reply blocks auto-booking."""
        context = semantic_intent.current_context()
        if context is None or not callable(getattr(context, "interpret", None)):
            raise RuntimeError("Meeting reply interpretation requires the shared SDK context.")
        path = f"/me/chats/{quote(row['target_chat'], safe='')}/messages"
        data = await self.work_iq_fetch(f"{path}?$orderby=createdDateTime%20desc&$top=10")
        entries = data.get("value")
        if not isinstance(entries, list) or not 1 <= len(entries) <= 10:
            raise ValueError("Work IQ could not verify Teams message coverage.")
        sent = moment(row["sent"])
        previous = None
        found = False
        seen: set[str] = set()
        replies: set[int | None] = set()
        verified: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
                raise ValueError("Work IQ returned a message without its ID.")
            created = moment(entry["createdDateTime"])
            if (previous is not None and created > previous) or entry["id"] in seen:
                raise ValueError("Work IQ returned inconsistent Teams message ordering.")
            seen.add(entry["id"])
            previous = created
            sender = entry.get("from")
            user = sender.get("user") if isinstance(sender, dict) else None
            identity = user.get("id") if isinstance(user, dict) else None
            if entry["id"] == row["message_id"]:
                if created != sent or identity != self.agent or entry.get("deletedDateTime"):
                    raise ValueError("The original Teams probe could not be verified.")
                found = True
                continue
            if created < sent or entry.get("messageType") == "systemEventMessage" or identity == self.agent:
                continue
            body = entry.get("body")
            content = body.get("content") if isinstance(body, dict) else None
            plain = html.unescape(re.sub(r"<[^>]*>", "", content)).strip() if isinstance(content, str) else ""
            if (identity == row["participant"] and plain and not entry.get("deletedDateTime")
                    and not entry.get("lastEditedDateTime") and created <= moment(row["next_run"])):
                verified.append(plain)
            else:
                replies.add(None)
        # A capped page cannot prove that all messages tied with the probe were seen.
        if not found or ((data.get("@odata.nextLink") or len(entries) == 10)
                         and (previous is None or previous >= sent)):
            raise ValueError("Work IQ could not verify Teams message coverage.")
        for plain in verified:
            choice = await semantic_intent.interpret_meeting_reply(plain, row)
            replies.add(choice if type(choice) is int and 1 <= choice <= len(row["slots"]) else None)
        return replies

    async def share_material(self, item: str, participants: set[str]) -> str:
        raise ValueError("Meeting materials are unavailable on the verified Work IQ route.")

    async def invite(self, row: dict, start: datetime, end: datetime, links: list[str]) -> str:
        addresses = row["addresses"]
        body = "".join(f'<p><a href="{html.escape(link, quote=True)}">会議資料 {index}</a></p>'
                       for index, link in enumerate(links, 1))
        created = await self.work_iq_entity("create_entity", "parentUrl", "/me/events", {
            "transactionId": row["id"], "subject": row["subject"],
            "body": {"contentType": "HTML", "content": body},
            "start": graph_utc(start), "end": graph_utc(end),
            "attendees": [{"emailAddress": {"address": address}, "type": "required"} for address in addresses],
            **({"isOnlineMeeting": True, "onlineMeetingProvider": "teamsForBusiness"} if row["online"] else {}),
        }, 201)
        event_id = created.get("id")
        if not isinstance(event_id, str) or event_id in {"", ".", ".."}:
            raise ValueError("Work IQ did not return the created calendar event ID.")
        event = await self.work_iq_fetch(f"/me/events/{quote(event_id, safe='')}")
        attendees = event.get("attendees") or []
        content = html.unescape((event.get("body") or {}).get("content", ""))
        if (event.get("id") != event_id or event.get("transactionId") != row["id"]
                or event.get("subject") != row["subject"]
                or event.get("isOrganizer") is not True or event.get("isCancelled") is not False
                or not same_graph_time((event.get("start") or {}).get("dateTime"), start)
                or not same_graph_time((event.get("end") or {}).get("dateTime"), end)
                or any((event.get(field) or {}).get("timeZone") != "UTC" for field in ("start", "end"))
                or len(attendees) != 2 or any(entry.get("type") != "required" for entry in attendees)
                or {entry["emailAddress"]["address"].casefold() for entry in attendees} != set(addresses)
                or (row["online"] and not (event.get("onlineMeeting") or {}).get("joinUrl"))
                or any(link not in content for link in links)):
            raise ValueError("Exchange did not confirm the intended meeting.")
        return event_id
