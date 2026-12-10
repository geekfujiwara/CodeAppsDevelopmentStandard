"""Graph operations for a verified private meeting-coordination request."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlsplit

from .calendar_availability import graph_utc
from .calendar_writes import same_graph_time
from .file_delivery import create_read_link, grant_users_read, save_file
from .reactions import GRAPH_BASE
from .teams_notice import read_chat_roster

INTERVAL = timedelta(minutes=5)


def moment(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Meeting timestamp lacks a timezone.")
    return parsed.astimezone(timezone.utc)


class MeetingGraph:
    def __init__(self, client, token: str, agent: str, tenant: str) -> None:
        self.client, self.token, self.agent, self.tenant = client, token, agent, tenant
        self.headers = {"Authorization": f"Bearer {token}"}

    async def get(self, url: str, **kwargs) -> dict:
        response = await self.client.get(url, headers=self.headers, **kwargs)
        response.raise_for_status()
        return response.json()

    async def post(self, url: str, body: dict, expected: int) -> dict:
        response = await self.client.post(url, headers=self.headers, json=body)
        response.raise_for_status()
        if response.status_code != expected:
            raise ValueError("The Graph write was not confirmed.")
        return response.json()

    async def verify_chat(self, chat: str, participant: str) -> None:
        identity = await self.get(f"{GRAPH_BASE}/me", params={"$select": "id"})
        kind, members = await read_chat_roster(self.client, self.token, chat)
        if (identity.get("id") != self.agent or self.agent == participant
                or kind != "oneOnOne" or len(members) != 2
                or {member.get("userId") for member in members} != {self.agent, participant}
                or any(member.get("tenantId") != self.tenant
                       or not isinstance(member.get("roles"), list)
                       or not set(member["roles"]) <= {"owner", "member"} for member in members)):
            raise ValueError("The agent identity or internal one-on-one chat was not verified.")

    async def free(self, addresses: list[str], start: datetime, end: datetime) -> str:
        count, remainder = divmod(end - start, INTERVAL)
        if len(set(addresses)) != 2 or not count or remainder or end - start > timedelta(days=1):
            raise ValueError("Free/busy requires two distinct mailboxes and a five-minute aligned period.")
        data = await self.post(f"{GRAPH_BASE}/me/calendar/getSchedule", {
            "schedules": addresses, "startTime": graph_utc(start), "endTime": graph_utc(end),
            "availabilityViewInterval": int(INTERVAL.total_seconds() / 60),
        }, 200)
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
        extensions = {"image/png": "png", "image/jpeg": "jpg"}
        if not 0 < len(data) <= 8 * 1024 * 1024 or content_type not in extensions:
            raise ValueError("Only a generated PNG/JPEG up to 8 MiB can be carried into this meeting.")
        item = await save_file(self.client, self.headers,
                               f"meeting-{request_id}-{index}.{extensions[content_type]}", data, conflict="fail")
        if item.get("size") != len(data):
            raise ValueError("OneDrive did not confirm the expected material size.")
        return item["id"]

    async def ask(self, row: dict, text: str) -> tuple[str, str, datetime]:
        chat = await self.post(f"{GRAPH_BASE}/chats", {
            "chatType": "oneOnOne",
            "members": [{
                "@odata.type": "#microsoft.graph.aadUserConversationMember",
                "roles": ["owner"], "user@odata.bind": f"{GRAPH_BASE}/users('{user}')",
            } for user in (self.agent, row["participant"])],
        }, 201)
        chat_id = chat["id"]
        await self.verify_chat(chat_id, row["participant"])
        message = await self.post(f"{GRAPH_BASE}/chats/{quote(chat_id, safe='')}/messages", {
            "body": {"contentType": "text", "content": text},
        }, 201)
        if not message.get("id") or not isinstance(message.get("createdDateTime"), str):
            raise ValueError("Teams did not confirm the message ID and sent time.")
        return chat_id, message["id"], moment(message["createdDateTime"])

    async def replies(self, row: dict) -> set[int | None]:
        """Find replies after the verified probe; any unrecognized reply blocks auto-booking."""
        base = f"{GRAPH_BASE}/chats/{quote(row['target_chat'], safe='')}/messages"
        url, params = base, {"$orderby": "createdDateTime desc", "$top": "50"}
        sent = moment(row["sent"])
        previous = None
        found = False
        replies: set[int | None] = set()
        for _ in range(10):
            data = await self.get(url, params=params)
            for entry in data["value"]:
                created = moment(entry["createdDateTime"])
                if previous is not None and created > previous:
                    raise ValueError("Teams returned messages out of order.")
                previous = created
                identity = ((entry.get("from") or {}).get("user") or {}).get("id")
                if entry["id"] == row["message_id"]:
                    if created != sent or identity != self.agent or entry.get("deletedDateTime"):
                        raise ValueError("The original Teams probe could not be verified.")
                    found = True
                    continue
                if created < sent:
                    if found:
                        return replies
                    raise ValueError("The Teams history did not include the original probe.")
                if entry.get("messageType") == "systemEventMessage":
                    continue
                if identity == self.agent:
                    continue
                content = (entry.get("body") or {}).get("content", "")
                plain = html.unescape(re.sub(r"<[^>]*>", "", content)).strip()
                match = re.fullmatch(rf"{row['id']} ([1-3])", plain, re.IGNORECASE)
                if (identity == row["participant"] and match and not entry.get("deletedDateTime")
                        and not entry.get("lastEditedDateTime") and created <= moment(row["next_run"])):
                    replies.add(int(match[1]))
                else:
                    replies.add(None)
            url = data.get("@odata.nextLink")
            if not url:
                if found:
                    return replies
                break
            follow, expected = urlsplit(url), urlsplit(base)
            if (follow.scheme, follow.netloc, unquote(follow.path), follow.fragment) != (
                expected.scheme, expected.netloc, unquote(expected.path), ""
            ):
                raise ValueError("Teams returned an unexpected paging endpoint.")
            params = None
        raise ValueError("Teams message coverage could not be verified.")

    async def share_material(self, item: str, participants: set[str]) -> str:
        url = await create_read_link(self.client, self.headers, item, "users")
        link = await grant_users_read(self.client, self.headers, item, url, participants, strict=True)
        permissions = await self.get(f"{GRAPH_BASE}/me/drive/items/{quote(item, safe='')}/permissions")
        if (permissions.get("@odata.nextLink") or not isinstance(permissions.get("value"), list)
                or any(p.get("link") and p["link"].get("scope") != "users" for p in permissions["value"])):
            raise ValueError("OneDrive returned an unexpected broader sharing link.")
        if urlsplit(link).scheme != "https":
            raise ValueError("OneDrive did not return an HTTPS sharing link.")
        return link

    async def invite(self, row: dict, start: datetime, end: datetime, links: list[str]) -> str:
        addresses = row["addresses"]
        body = "".join(f'<p><a href="{html.escape(link, quote=True)}">会議資料 {index}</a></p>'
                       for index, link in enumerate(links, 1))
        created = await self.post(f"{GRAPH_BASE}/me/events", {
            "transactionId": row["id"], "subject": row["subject"],
            "body": {"contentType": "HTML", "content": body},
            "start": graph_utc(start), "end": graph_utc(end),
            "attendees": [{"emailAddress": {"address": address}, "type": "required"} for address in addresses],
            **({"isOnlineMeeting": True, "onlineMeetingProvider": "teamsForBusiness"} if row["online"] else {}),
        }, 201)
        event_id = created["id"]
        event = await self.get(f"{GRAPH_BASE}/me/events/{quote(event_id, safe='')}")
        attendees = event.get("attendees") or []
        content = html.unescape((event.get("body") or {}).get("content", ""))
        if (event.get("id") != event_id or event.get("subject") != row["subject"]
                or event.get("isOrganizer") is not True or event.get("isCancelled") is not False
                or not same_graph_time((event.get("start") or {}).get("dateTime"), start)
                or not same_graph_time((event.get("end") or {}).get("dateTime"), end)
                or any((event.get(field) or {}).get("timeZone") != "UTC" for field in ("start", "end"))
                or len(attendees) != 2
                or {entry["emailAddress"]["address"].casefold() for entry in attendees} != set(addresses)
                or (row["online"] and not (event.get("onlineMeeting") or {}).get("joinUrl"))
                or any(link not in content for link in links)):
            raise ValueError("Exchange did not confirm the intended meeting.")
        return event_id
