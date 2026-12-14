"""Deliver explicitly authorized Teams reports and messages without modelling their contents."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx

from .incoming_files import has_files
from .meeting_graph import MeetingGraph, moment
from .private_transport import private_transport
from .schedules import Conflict, Rows, StateStoreRows
from .teams_notice import Requester, resolve_requester
from .work_iq_tools import WORK_IQ_SCOPE, search_internal_people

logger = logging.getLogger(__name__)
STORE = "teammate-daily-reports-v1"
TTL = timedelta(days=2)
_REQUEST = re.compile(
    r"(?P<who>[^「」『』\"、。！？?!\r\n]{1,80}?)\s*に\s*(?:今日|本日)の日報を"
    r"(?:提出するように(?:言って|伝えて|頼んで)|提出してもらって)(?:ください|ね)?"
    r"(?:[。！!][ \t]*(?:返ってきたら教えて|届いたらこのチャットに送って)(?:ください|ね)?)?[。！!]?"
)
_SUBMISSION = re.compile(
    r"^(?:お疲れ(?:さま|様)です[。！! \t\r\n]+)?(?:こちらが[ \t]*)?"
    r"(?:(?:今日|本日)の)?日報(?:を(?:提出|送付|共有)します|(?:です|になります))?"
    r"(?=[。！!\s:：]|$)"
)
_REPORT_BODY = re.compile(
    _SUBMISSION.pattern + r"(?:[ \t]+(?P<code>[0-9a-f]{12})(?=[ \t\r\n。！!:：]|$))?"
    r"[ \t]*(?:[。！!:：][ \t]*|[ \t]*\r?\n)[ \t\r\n]*(?P<body>.+)$", re.I | re.S,
)
_RELAY = re.compile(
    r"(?P<who>[^「」『』\"、。！？?!\r\n]{1,80}?)\s*に\s*[「『](?P<body>[^」』]+)[」』]\s*"
    r"(?:(?:と|って)\s*)?(?:Teams\s*で\s*)?(?:伝えて|送って|返信して|連絡して)(?:ください|ね)?[。！!]?",
    re.I,
)
_REPORT_RELAY = re.compile(
    r"(?P<who>[^「」『』\"、。！？?!\r\n]{1,80}?)\s*に\s*"
    r"(?P<body>(?:(?:今日|本日)の)?日報を(?:提出|送付|送信)(?:した|しました))"
    r"(?:ことを|と|って)\s*(?:Teams\s*で\s*)?(?:伝えて|連絡して|返信して)(?:ください|ね)?[。！!]?",
    re.I,
)
_NO_REQUEST = "このチャットに対応する受付中の日報依頼を確認できませんでした。転送していません。"
_UNKNOWN = "日報の送信結果を確認できませんでした。重複を避けるため、自動で再送しません。"


def report_recipient(text: str) -> str | None:
    match = _REQUEST.fullmatch(text.strip())
    return (re.sub(r"\s*(?:さん|氏|様)$", "", match["who"]).strip() or None) if match else None


def relay_message(text: str) -> tuple[str, str] | None:
    match = _RELAY.fullmatch(text.strip()) or _REPORT_RELAY.fullmatch(text.strip())
    if not match:
        return None
    recipient = re.sub(r"\s*(?:さん|氏|様)$", "", match["who"]).strip()
    return (recipient, match["body"].strip()) if recipient else None


def is_private_team_handoff(text: str) -> bool:
    return bool(report_recipient(text) or is_report_submission(text) or relay_message(text))


def is_report_submission(text: str) -> bool:
    return _SUBMISSION.match(text.lstrip()) is not None


def hosted_report_rows(credential) -> StateStoreRows:
    if not os.getenv("FOUNDRY_HOSTING_ENVIRONMENT"):
        raise RuntimeError("Daily reports require the shared Foundry state store.")
    return StateStoreRows(credential, name=STORE, ttl=int(TTL.total_seconds()))


def _activity_time(timestamp: datetime, now: datetime) -> datetime:
    if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
        raise ValueError("Teams did not provide an authenticated message timestamp.")
    timestamp = timestamp.astimezone(timezone.utc)
    if not now - timedelta(days=1) < timestamp <= now + timedelta(minutes=1):
        raise ValueError("The Teams message is outside the accepted time window.")
    return timestamp


class DailyReports:
    def __init__(self, rows: Rows, teams: MeetingGraph, *, domains: set[str]) -> None:
        self.rows, self.teams, self.domains = rows, teams, domains

    def _key(self, participant: str) -> str:
        scope = "|".join(str(UUID(value)) for value in (self.teams.tenant, self.teams.agent, participant))
        return hashlib.sha256(scope.encode()).hexdigest()

    async def _resolve_recipient(self, requester: Requester, recipient: str) -> tuple[str, str] | None:
        from .attachment_tools import _pick_single_colleague

        people = await search_internal_people(
            self.teams.work_iq_token, self.teams.agent, recipient, 10, require_complete=True,
        )
        person, _ = _pick_single_colleague(people, recipient)
        identity = recipient.casefold()
        if person is None or not (
            any(str(person.get(field) or "").casefold() == identity
                for field in ("displayName", "mail", "userPrincipalName"))
            or identity in str(person.get("displayName") or "").casefold().split()
        ):
            return None
        participant = str(UUID(person["id"]))
        if (participant in {requester.id, self.teams.agent}
                or not any(str(person.get(field) or "").casefold().rpartition("@")[2] in self.domains
                           for field in ("mail", "userPrincipalName"))):
            raise ValueError("The recipient is not a distinct internal colleague.")
        return participant, person["displayName"]

    async def relay(self, *, requester: Requester, chat: str, message_id: str, timestamp: datetime,
                    recipient: str, body: str) -> str:
        now = datetime.now(timezone.utc)
        received = _activity_time(timestamp, now)
        if not message_id:
            raise ValueError("This Teams message request is no longer current.")
        if not body or len(body) > 8000:
            return "伝言の本文を8,000文字以内で教えてください。送信していません。"
        await self.teams.verify_chat(chat, requester.id)
        key = hashlib.sha256(f"relay|{self._key(requester.id)}|{chat}|{message_id}".encode()).hexdigest()
        found = await self.rows.get(key)
        if found:
            return self._relay_status(found[0])
        if now - received >= timedelta(minutes=15):
            raise ValueError("This Teams message request is no longer current.")
        target = await self._resolve_recipient(requester, recipient)
        if target is None:
            return "相手を一人に特定できませんでした。フルネームか社内メールアドレスを教えてください。"
        participant, name = target
        row = {"requester": requester.id, "return_chat": chat, "request_id": message_id,
               "participant": participant, "state": "sending"}
        try:
            await self.rows.create(key, row)
        except Conflict:
            return self._relay_status(None)
        saved = await self.rows.get(key)
        if saved is None or saved[0] != row or not saved[1]:
            raise RuntimeError("The Teams message reservation was not verified.")
        async with private_transport():
            target_chat, sent_id, _ = await self.teams.ask(row, f"{requester.name}さんからの伝言です。\n\n{body}")
        await self.rows.put(key, {**row, "state": "sent", "target_chat": target_chat, "sent_id": sent_id}, saved[1])
        return f"{name}さんに Teams で伝言を届けました。"

    @staticmethod
    def _relay_status(row: dict | None) -> str:
        if row and row["state"] == "sent":
            return "この伝言は送信済みです。再送はしていません。"
        return "伝言の送信結果を確認できませんでした。重複を避けるため、自動で再送しません。"

    async def request(self, *, requester: Requester, chat: str, message_id: str, timestamp: datetime,
                      recipient: str, zone: str) -> str:
        now = datetime.now(timezone.utc)
        received = _activity_time(timestamp, now)
        if not message_id or now - received >= timedelta(minutes=15):
            raise ValueError("This report request is no longer current.")
        await self.teams.verify_chat(chat, requester.id)
        target = await self._resolve_recipient(requester, recipient)
        if target is None:
            return "相手を一人に特定できませんでした。フルネームか社内メールアドレスを教えてください。"
        participant, name = target

        key = self._key(participant)
        local = received.astimezone(ZoneInfo(zone))
        if local.date() != now.astimezone(local.tzinfo).date():
            raise ValueError("The daily report request no longer refers to today.")
        date = local.date().isoformat()
        row = {
            "requester": requester.id, "return_chat": chat, "request_id": message_id,
            "participant": participant, "date": date, "expires": (received + timedelta(days=1)).isoformat(),
            "state": "requesting",
        }
        found = await self.rows.get(key)
        if found and (
            found[0]["request_id"] == message_id
            or (moment(found[0]["expires"]) > now
                and (found[0]["state"] != "delivered" or found[0]["date"] == date))
        ):
            if found[0]["requester"] != requester.id:
                return "この相手への日報依頼はすでに受付中です。新たには送信していません。"
            if found[0]["state"] in {"requesting", "delivering"}:
                return _UNKNOWN
            return "この相手にはすでに日報を依頼しています。再送はしていません。"
        try:
            if found:
                await self.rows.put(key, row, found[1])
            else:
                await self.rows.create(key, row)
        except Conflict:
            return _UNKNOWN
        reserved = await self.rows.get(key)
        if reserved is None or reserved[0] != row or not reserved[1]:
            raise RuntimeError("The request reservation was not verified.")

        async with private_transport():
            target_chat, sent_id, sent_at = await self.teams.ask(row, (
                f"{requester.name}さんから、{date} の日報の提出をお願いします。\n\n"
                f"「今日の日報です」など、日報だと分かるようにこのチャットで返信いただければ、"
                f"{requester.name}さんに本文をお届けします。"
            ))
        await self.rows.put(key, {
            **row, "target_chat": target_chat, "sent_id": sent_id, "sent_at": sent_at.isoformat(),
            "state": "waiting",
        }, reserved[1])
        logger.info("Daily report request sent; awaiting submission")
        return f"{name}さんに Teams で日報をお願いしました。返信が届いたら、このチャットにお届けします。"

    async def submit(self, *, sender: Requester, chat: str, message_id: str, timestamp: datetime,
                     text: str, reply_to_id: str = "") -> str:
        report = _REPORT_BODY.fullmatch(text.strip())
        if report is None or not report["body"].strip() or len(report["body"].strip()) > 8000:
            return "日報の本文を確認できませんでした。日報と分かる一言と本文（8,000文字以内）を送ってください。まだ転送していません。"
        body = report["body"].strip()
        now = datetime.now(timezone.utc)
        received = _activity_time(timestamp, now)
        if not message_id:
            raise ValueError("The Teams reply has no message ID.")
        key = self._key(sender.id)
        found = await self.rows.get(key)
        if not found:
            return _NO_REQUEST
        row, etag = found
        if (row["participant"] != sender.id
                or row.get("target_chat") != chat or moment(row["expires"]) <= now):
            return _NO_REQUEST
        code = report["code"]
        if ((code and not secrets.compare_digest(row.get("code", ""), code.casefold()))
                or (reply_to_id and reply_to_id != row["sent_id"])
                or received < moment(row["sent_at"])):
            return _NO_REQUEST
        if row["state"] == "delivering":
            return _UNKNOWN
        if row["state"] == "delivered":
            return "日報は受付済みです。重複して送信していません。"
        if row["state"] != "waiting":
            return _NO_REQUEST

        await self.teams.verify_chat(row["return_chat"], row["requester"])
        claimed = {**row, "state": "delivering", "reply_id": message_id}
        try:
            await self.rows.put(key, claimed, etag)
        except Conflict:
            return "別の処理でこの日報を受け付けています。追加送信はしていません。"
        saved = await self.rows.get(key)
        if saved is None or saved[0] != claimed or not saved[1]:
            raise RuntimeError("The submission reservation was not verified.")
        async with private_transport():
            posted = await self.teams.work_iq_entity(
                "create_entity", "parentUrl", f"/chats/{quote(row['return_chat'], safe='')}/messages",
                {"body": {"contentType": "text", "content": f"{sender.name}さんの日報（{row['date']}）\n\n{body}"}},
                201,
            )
        if (not isinstance(posted.get("id"), str) or not posted["id"]
                or ((posted.get("from") or {}).get("user") or {}).get("id") != self.teams.agent):
            raise ValueError("Teams did not confirm delivery as the hired agent.")
        await self.rows.put(key, {**claimed, "state": "delivered", "delivery_id": posted["id"]}, saved[1])
        logger.info("Daily report submission delivered")
        return "日報を受け取り、依頼者の Teams チャットに届けました。ありがとうございます。"


async def handle_daily_report(activity, text: str, *, recipient: str | None,
                              graph_token, credential, zone: str) -> str:
    """Run only inside the isolated SDK tool, with participants bound to the activity."""
    relay = relay_message(text)
    agent = str(UUID(os.getenv("AGENTIC_USER_ID", "")))
    tenant = str(UUID(os.getenv("CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID", "")))
    domains = {domain.strip().casefold() for domain in
               os.getenv("ORGANIZATION_INTERNAL_DOMAINS", "").split(",") if domain.strip()}
    async with private_transport(), httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        delegated = await graph_token("https://graph.microsoft.com/.default")
        if not delegated:
            raise ValueError("The delegated Teams token is unavailable.")
        sender = await resolve_requester(client, delegated, activity, agent, tenant, domains)
        if has_files(activity):
            return "この機能は本文のみ対応しています。添付は送らず、チャットに本文を書いてください。"
        work_iq = await graph_token(WORK_IQ_SCOPE)
        if not work_iq:
            raise ValueError("The delegated Work IQ token is unavailable.")
        rows = hosted_report_rows(credential)
        try:
            reports = DailyReports(rows, MeetingGraph(client, agent, tenant, work_iq), domains=domains)
            if relay is not None:
                return await reports.relay(
                    requester=sender, chat=activity.conversation.id, message_id=activity.id,
                    timestamp=activity.timestamp, recipient=relay[0], body=relay[1],
                )
            if recipient is not None:
                return await reports.request(
                    requester=sender, chat=activity.conversation.id, message_id=activity.id,
                    timestamp=activity.timestamp, recipient=recipient, zone=zone,
                )
            return await reports.submit(
                sender=sender, chat=activity.conversation.id, message_id=activity.id,
                timestamp=activity.timestamp, text=text, reply_to_id=activity.reply_to_id or "",
            )
        finally:
            await rows.close()
