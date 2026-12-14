"""Collect an explicitly submitted daily report in Teams without modelling its contents."""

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
_SUBMISSION = re.compile(r"^(?:日報を提出します|今日の日報です|本日の日報です)(?=[。\s:：]|$)")
_REPORT_BODY = re.compile(
    r"^(?:日報を提出します|今日の日報です|本日の日報です)(?:[ \t]+(?P<code>[0-9a-f]{12}))?"
    r"[。！!]?[ \t]*\r?\n(?P<body>.+)$", re.I | re.S,
)
_NO_REQUEST = "このチャットに対応する受付中の日報依頼を確認できませんでした。転送していません。"
_UNKNOWN = "日報の送信結果を確認できませんでした。重複を避けるため、自動で再送しません。"


def report_recipient(text: str) -> str | None:
    match = _REQUEST.fullmatch(text.strip())
    return (re.sub(r"\s*(?:さん|氏|様)$", "", match["who"]).strip() or None) if match else None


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

    async def request(self, *, requester: Requester, chat: str, message_id: str, timestamp: datetime,
                      recipient: str, zone: str) -> str:
        from .attachment_tools import _pick_single_colleague

        now = datetime.now(timezone.utc)
        received = _activity_time(timestamp, now)
        if not message_id or now - received >= timedelta(minutes=15):
            raise ValueError("This report request is no longer current.")
        await self.teams.verify_chat(chat, requester.id)
        people = await search_internal_people(
            self.teams.work_iq_token, self.teams.agent, recipient, 10, require_complete=True,
        )
        person, _ = _pick_single_colleague(people, recipient)
        if person is None:
            return "相手を一人に特定できませんでした。フルネームか社内メールアドレスを教えてください。"
        participant = str(UUID(person["id"]))
        if (participant in {requester.id, self.teams.agent}
                or not any(person[field].casefold().rpartition("@")[2] in self.domains
                           for field in ("mail", "userPrincipalName"))):
            raise ValueError("The report recipient is not a distinct internal colleague.")

        key = self._key(participant)
        local = received.astimezone(ZoneInfo(zone))
        if local.date() != now.astimezone(local.tzinfo).date():
            raise ValueError("The daily report request no longer refers to today.")
        date = local.date().isoformat()
        row = {
            "requester": requester.id, "return_chat": chat, "request_id": message_id,
            "participant": participant, "date": date, "expires": (received + timedelta(days=1)).isoformat(),
            "state": "requesting", "code": secrets.token_hex(6),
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
                f"このチャットへの返信の1行目に、次の行を貼り付けてください。\n\n"
                f"日報を提出します {row['code']}\n\n"
                f"続けて改行し、日報の本文を書いてください。本文だけを依頼者の1対1チャットにお届けします。"
            ))
        await self.rows.put(key, {
            **row, "target_chat": target_chat, "sent_id": sent_id, "sent_at": sent_at.isoformat(),
            "state": "waiting",
        }, reserved[1])
        logger.info("Daily report request sent; awaiting submission")
        return f"{person['displayName']}さんに Teams で日報をお願いしました。返信が届いたら、このチャットにお届けします。"

    async def submit(self, *, sender: Requester, chat: str, message_id: str, timestamp: datetime,
                     text: str, owner: str, reply_to_id: str = "") -> str:
        report = _REPORT_BODY.fullmatch(text.strip())
        if report is None or not report["body"].strip() or len(report["body"].strip()) > 8000:
            return "依頼メッセージの「日報を提出します」で始まる1行を貼り付け、次の行に本文（8,000文字以内）を書いてください。"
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
        if (row["participant"] != sender.id or row["requester"] != owner
                or row.get("target_chat") != chat or moment(row["expires"]) <= now):
            return _NO_REQUEST
        code = report["code"]
        if not (secrets.compare_digest(row["code"], code.casefold()) if code
                else reply_to_id and reply_to_id == row["sent_id"]):
            return "依頼と返信を紐付けられませんでした。依頼メッセージの「日報を提出します」で始まる1行を貼り付けてください。"
        if received < moment(row["sent_at"]):
            return _NO_REQUEST
        if row["state"] == "delivering":
            return _UNKNOWN
        if row["state"] == "delivered":
            return "日報は受付済みです。重複して送信していません。"
        if row["state"] != "waiting":
            return _NO_REQUEST

        await self.teams.verify_chat(row["return_chat"], owner)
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
    owner = str(UUID(os.getenv("TEAMMATE_OWNER_ID", "")))
    agent = str(UUID(os.getenv("AGENTIC_USER_ID", "")))
    tenant = str(UUID(os.getenv("CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID", "")))
    domains = {domain.strip().casefold() for domain in
               os.getenv("ORGANIZATION_INTERNAL_DOMAINS", "").split(",") if domain.strip()}
    async with private_transport(), httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        delegated = await graph_token("https://graph.microsoft.com/.default")
        if not delegated:
            raise ValueError("The delegated Teams token is unavailable.")
        sender = await resolve_requester(client, delegated, activity, agent, tenant, domains)
        if recipient is not None and sender.id != owner:
            logger.info("Daily report request rejected: requester is not the owner")
            return "日報の回収依頼は、オーナーとの1対1チャットで受け付けています。"
        if has_files(activity):
            return "この機能は本文のみ対応しています。添付は送らず、チャットに本文を書いてください。"
        work_iq = await graph_token(WORK_IQ_SCOPE)
        if not work_iq:
            raise ValueError("The delegated Work IQ token is unavailable.")
        rows = hosted_report_rows(credential)
        try:
            reports = DailyReports(rows, MeetingGraph(client, agent, tenant, work_iq), domains=domains)
            if recipient is not None:
                return await reports.request(
                    requester=sender, chat=activity.conversation.id, message_id=activity.id,
                    timestamp=activity.timestamp, recipient=recipient, zone=zone,
                )
            return await reports.submit(
                sender=sender, chat=activity.conversation.id, message_id=activity.id,
                timestamp=activity.timestamp, text=text, owner=owner, reply_to_id=activity.reply_to_id or "",
            )
        finally:
            await rows.close()
