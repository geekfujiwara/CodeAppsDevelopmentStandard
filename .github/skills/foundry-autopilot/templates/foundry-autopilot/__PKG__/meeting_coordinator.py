"""Approval, probe and deadline processing for one internal meeting at a time."""
from __future__ import annotations

from collections.abc import Callable
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import httpx2
from azure.core.exceptions import AzureError
from copilot import define_tool
from copilot.tools import ToolResult
from mcp.shared.exceptions import MCPError
from pydantic import AwareDatetime, BaseModel, Field

from .calendar_writes import CalendarWriteBlocked
from . import semantic_intent
from .meeting_graph import INTERVAL, MeetingGraph, moment
from .meeting_state import bucket_key
from .teams_notice import AgentChatError
from .work_iq_tools import WORK_IQ_SCOPE, search_internal_people

logger = logging.getLogger(__name__)
TOOL = "prepare_internal_meeting"
TOOL_DESCRIPTION = (
    "Prepare a verified internal meeting proposal. Call only when the user asks "
    "to coordinate a meeting. Party name must be literal in this request. "
    "This tool cannot send a probe or invite. Meeting materials are not supported."
)
WAIT = timedelta(minutes=3)
GRACE = timedelta(minutes=2)
FAILURES = (AzureError, httpx.HTTPError, httpx2.HTTPError, MCPError, KeyError, TypeError, ValueError, RuntimeError)
_COMMAND = re.compile(r"打診\s+(m-[0-9a-f]{12})(?:\s+(?:3分無返信なら候補([1-3])|(手動確認)))?[。.]?", re.I)
_CHECK = re.compile(r"返信確認\s+(m-[0-9a-f]{12})[。.]?", re.I)
PROPOSAL_INSTRUCTIONS = (
    "\n\nこの会議調整には prepare_internal_meeting だけを使います。本人が書いた相手名をそのまま渡し、"
    "共通空き検索の期間・所要時間・件名・形式を渡してください。資料付きの会議は未対応と伝えてください。"
    "候補が確定した場合はシステムが候補・相手・自然な承認方法を本文に付けます。"
    "同じ案内を言い換えて重複させず、他の依頼があればその結果を返してください。"
    "人物が不明なら、次のメッセージで相手名のみ返すよう案内してください。"
    "打診も予約もまだ行わず、他の作業は続けてください。"
)


def iso_now() -> datetime:
    return datetime.now(timezone.utc)


def coordinates_meeting(text: str) -> bool:
    intent = semantic_intent.current_intent()
    context = semantic_intent.current_context()
    return bool(intent is not None and context is not None and intent.meeting
                and semantic_intent.source_instruction_is_unquoted(context.message, intent.meeting_instruction))


def requires_material(text: str) -> bool:
    intent = semantic_intent.current_intent()
    context = semantic_intent.current_context()
    return bool(intent is not None and context is not None and intent.meeting_materials
                and semantic_intent.source_instruction_is_unquoted(context.message, intent.meeting_instruction))


def is_approval_request(text: str) -> bool:
    intent = semantic_intent.current_intent()
    return intent is not None and intent.meeting_decision in {"probe", "check"}


def is_name_reply(text: str) -> bool:
    intent = semantic_intent.current_intent()
    return bool(intent is not None and intent.meeting_followup and intent.meeting_participant)


def approval(text: str, row: dict) -> int | None:
    """0 is permission to ask only; a positive integer also permits timeout booking."""
    intent = semantic_intent.current_intent()
    if intent is None or intent.meeting_decision != "probe" or not matches_proposal(text, row):
        return None
    fallback = intent.meeting_fallback
    return fallback if type(fallback) is int and 0 <= fallback <= 3 else None


def matches_proposal(text: str, row: dict) -> bool:
    """Bind semantic permission to this stored proposal, never a guessed ID or person."""
    if any(value.casefold() != row["id"] for value in re.findall(r"m-[\w-]+", text, re.I)):
        return False
    intent = semantic_intent.current_intent()
    if intent is None:
        return False
    person = intent.meeting_participant.strip()
    if not person:
        return True
    known = {str(row.get(field) or "").casefold() for field in ("query", "name", "participant")}
    known.update(str(address).casefold() for address in row.get("addresses", [])[1:])
    return person.casefold() in text.casefold() and person.casefold() in known


def audit(row: dict, stage: str, outcome: str = "verified") -> None:
    logger.info("Meeting coordination: request=%s version=%s stage=%s outcome=%s",
                row["id"], os.getenv("FOUNDRY_AGENT_VERSION", ""), stage, outcome)


def meeting_failure_code(error: Exception) -> str:
    if isinstance(error, (CalendarWriteBlocked, AgentChatError)):
        return error.code
    if isinstance(error, httpx.HTTPStatusError):
        return f"http-{error.response.status_code}"
    return type(error).__name__


def offer(row: dict) -> str:
    zone = ZoneInfo(row["zone"])
    formatted = [
        f"{i}. {moment(start).astimezone(zone):%Y-%m-%d %H:%M}–{moment(end).astimezone(zone):%H:%M}"
        for i, (start, end) in enumerate(row["slots"], 1)
    ]
    materials = "図・画像や資料の添付・共有は未対応です。"
    timed = ("" if os.getenv("MEETING_COORDINATION_MANUAL_ONLY", "").strip().lower() == "true" else
             "打診だけなら「相手に確認して」とお返事ください。3分間無返信なら招待してよい場合は、"
             "その条件と希望の候補をお知らせください。\n")
    return (
        f"**{row['subject']}**：{row['name']}（{row['addresses'][1]}）との共通空き（{row['zone']}）\n"
        + "\n".join(formatted)
        + f"\n{'Teams 会議' if row['online'] else 'オンライン会議リンクなし'}。{materials}\n"
        + timed
        + "タイマーを使わず相手の回答後に確認する場合は「手動で確認したい」とお返事ください。"
        + "まだ送信・予約していません。"
    )


class PrepareMeeting(BaseModel):
    person: str = Field(min_length=1, max_length=80, description="Name or fragment written by the requester.")
    subject: str = Field(min_length=1, max_length=160)
    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(default=30, ge=5, le=120, multiple_of=5)
    online: bool = True


class MeetingCoordinator:
    def __init__(self, state, *, deadline, mirror=None) -> None:
        self.state = state
        self.deadline = deadline
        self.mirror = mirror

    async def record(self, row: dict, stage: str, *, scheduled: bool = False) -> None:
        audit(row, stage)
        if self.mirror:
            await self.mirror.record(
                query=f"Meeting coordination: {row['id']}", response=stage,
                tool_calls=[], actor="", source="schedule" if scheduled else "chat",
                conversation_id=row["reference"]["conversation"]["id"],
                runtime_version=os.getenv("FOUNDRY_AGENT_VERSION", ""),
            )

    @staticmethod
    async def graph(client, graph_token) -> MeetingGraph:
        mode = os.getenv("MEETING_GRAPH_ASSIST_ENABLED", "").strip().lower()
        if mode not in {"", "false", "true"}:
            raise ValueError("MEETING_GRAPH_ASSIST_ENABLED must be true or false.")
        work_iq = await graph_token(WORK_IQ_SCOPE)
        if not work_iq:
            raise CalendarWriteBlocked("workiq-consent", "The agent's delegated Work IQ token is unavailable.")
        teams_write_token = await graph_token("https://graph.microsoft.com/.default") if mode == "true" else None
        if mode == "true" and not teams_write_token:
            raise AgentChatError("graph-consent", "The hired agent's delegated Graph token is unavailable.")
        return MeetingGraph(
            client, os.environ["AGENTIC_USER_ID"],
            os.environ["CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID"], work_iq,
            teams_write_token=teams_write_token,
        )

    async def followup(self, activity, graph_token) -> str:
        text = activity.text or ""
        if not (is_approval_request(text) or is_name_reply(text)):
            return ""
        supplied = is_approval_request(text)
        sender = getattr(activity.from_property, "aad_object_id", "") or ""
        chat = getattr(activity.conversation, "id", "") or ""
        kind = str(getattr(activity.conversation, "conversation_type", "") or "").casefold()
        if not (sender and chat and kind in {"personal", "oneonone"}):
            return "社内 Teams の1対1で承認してください。打診も招待もしていません。" if supplied else ""
        try:
            found = await self.state.read(bucket_key(sender, chat))
            if not found or (not supplied and found[0]["stage"] != "needs-participant"):
                return "このチャットに承認できる候補がありません。送信していません。" if supplied else ""
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
                graph = await self.graph(client, graph_token)
                user = await self.requester(graph, activity)
                if supplied:
                    return await self.on_message(graph, activity, user)
                return await self.resolve_pending(graph, activity, user)
        except FAILURES as error:
            logger.warning("Meeting followup stopped: outcome=%s", meeting_failure_code(error))
            return "会議の確認処理結果を検証できませんでした。自動再送はしません。"

    async def has_pending_participant(self, activity) -> bool:
        sender = getattr(activity.from_property, "aad_object_id", "") or ""
        chat = getattr(activity.conversation, "id", "") or ""
        kind = str(getattr(activity.conversation, "conversation_type", "") or "").casefold()
        if not (sender and chat and kind in {"personal", "oneonone"}):
            return False
        found = await self.state.read(bucket_key(sender, chat))
        return bool(found and found[0]["stage"] == "needs-participant")

    @staticmethod
    async def requester(graph, activity):
        return await graph.requester(
            activity,
            {d.strip().casefold() for d in os.getenv("ORGANIZATION_INTERNAL_DOMAINS", "").split(",") if d.strip()},
        )

    def tool(self, activity, graph_token, images: list, zone: str, *, on_proposal: Callable[[str], None]):
        async def handler(params: PrepareMeeting, _invocation):
            try:
                async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
                    graph = await self.graph(client, graph_token)
                    user = await self.requester(graph, activity)
                    result = await self.prepare_tool_call(graph, activity, user, images, zone, params)
                    if isinstance(result, str) and result.startswith("**") and "）との共通空き（" in result:
                        on_proposal(result)
                    return result
            except FAILURES as error:
                logger.warning("Meeting requester verification failed: outcome=%s", meeting_failure_code(error))
                return ToolResult(text_result_for_llm="本人の委任認証に失敗しました。打診・招待は未実施です。",
                                  result_type="failure", error="meeting-requester")

        return define_tool(TOOL, description=TOOL_DESCRIPTION, handler=handler,
                           params_type=PrepareMeeting, skip_permission=True)

    async def approve(self, graph: MeetingGraph, key: str, row: dict, etag: str,
                      text: str, activity_id: str) -> str | None:
        if (row["agent"] != graph.agent or row["key"] != key
                or key != bucket_key(row["owner_id"], row["reference"]["conversation"]["id"])
                or not re.fullmatch(r"m-[0-9a-f]{12}", row["id"])):
            raise ValueError("Meeting approval does not match the stored proposal identity.")
        fallback = approval(text, row)
        if fallback is None:
            return None
        if (row["stage"] != "proposed" or iso_now() > moment(row["expires"])
                or activity_id in {row["activity_id"], row.get("approval_activity")}):
            return f"{row['id']} は期限切れか処理済みです。重複送信はしていません。"
        if fallback > len(row["slots"]):
            return f"{row['id']} にその候補番号はありません。まだ送信していません。"
        if all(moment(start) <= iso_now() + WAIT + GRACE for start, _ in row["slots"]):
            return f"{row['id']} の候補は直前すぎるため、打診は送信していません。"
        if fallback and moment(row["slots"][fallback - 1][0]) <= iso_now() + WAIT + GRACE:
            return f"{row['id']} の指定候補は直前すぎるため、打診は送信していません。"
        if row["graph_assist"] != graph.graph_assist:
            return f"{row['id']} は実行設定が変わったため、打診は送信していません。候補を取り直してください。"
        intent = semantic_intent.current_intent()
        manual = intent.meeting_manual if intent is not None else False
        if manual and fallback:
            return "手動確認と無返信時の招待は同時に指定できません。送信していません。"
        manual_setting = os.getenv("MEETING_COORDINATION_MANUAL_ONLY", "").strip().lower()
        if manual_setting not in {"", "true", "false"}:
            raise ValueError("Invalid manual meeting mode.")
        if manual_setting == "true" and not manual:
            return "手動確認専用です。タイマーを使わず相手に確認してよいかお知らせください。送信していません。"
        await graph.verify_chat(row["reference"]["conversation"]["id"], row["owner_id"])
        claimed = {**row, "stage": "sending", "approval_activity": activity_id}
        if not await self.state.save(key, claimed, etag):
            return f"{row['id']} は別の処理が更新したため、重複送信していません。"
        audit(row, "approved")
        zone = ZoneInfo(row["zone"])
        slots = "\n".join(
            f"{i}. {moment(start).astimezone(zone):%Y-%m-%d %H:%M}–{moment(end).astimezone(zone):%H:%M}"
            for i, (start, end) in enumerate(row["slots"], 1)
        )
        try:
            chat, message_id, sent = await graph.ask(
                row, f"📅 「{row['subject']}」の日程、どれが合いそうですか？\n\n"
                     f"候補（{row['zone']}）\n{slots}\n\n"
                     f"合う枠があれば、{'期限内に' if manual else '3分以内に'}希望の候補や日時を自然な言葉で教えてください。\n"
                     + (f"有効期限：{moment(row['expires']).astimezone(zone):%Y-%m-%d %H:%M}（{row['zone']}）\n"
                        if manual else "")
                     + "どれも難しければ、そのまま教えてもらえたら助かります！",
            )
            audit(row, "graph-probe-sent" if graph.graph_assist else "workiq-probe-sent")
            latest = await self.state.read(key)
            registering = {
                **claimed, "stage": "manual-waiting" if manual else "registering",
                "manual": manual, "fallback": fallback, "target_chat": chat,
                "message_id": message_id, "sent": sent.isoformat(),
                "next_run": row["expires"] if manual else (sent + WAIT).isoformat(),
                "run_token": "" if manual else secrets.token_urlsafe(24),
            }
            if not latest or latest[0] != claimed or not await self.state.save(key, registering, latest[1]):
                raise RuntimeError("The confirmed probe could not be scheduled.")
        except FAILURES as error:
            audit(row, "probe-or-registration", meeting_failure_code(error))
            return f"{row['id']} の打診または期限登録を確認できませんでした。招待せず、自動再送もしません。"
        if manual:
            await self.record(row, "manual-probe-sent")
            return (f"{row['id']} の打診を送信しました。タイマー・無返信招待は使いません。"
                    "相手の回答後、有効期限内に「返信を確認して」とお知らせください。"
                    "確認できた相手の候補回答と最新の共通空きが一致した場合だけ招待します。")
        try:
            await self.deadline.register(registering)
            latest = await self.state.read(key)
            if (not latest or latest[0] != registering
                    or not await self.state.save(key, {**registering, "stage": "waiting"}, latest[1])):
                raise RuntimeError("The confirmed routine could not be armed in meeting state.")
        except FAILURES as error:
            audit(row, "deadline-registration-failed", type(error).__name__)
            return (f"{row['id']} の打診は送信しましたが、Foundry ルーチンの登録を確認できませんでした。"
                    "自動で再登録せず、会議の状態を確認してください。")
        await self.record(row, "deadline-registered")
        return (
            f"{row['id']} の打診を Teams で送信しました。送信確認から3分後に返信を確認します。"
            + (f"無返信なら候補{fallback}の空きを再確認します。" if fallback else "無返信なら招待しません。")
        )

    async def on_message(self, graph: MeetingGraph, activity, requester) -> str:
        chat = activity.conversation.id
        key = bucket_key(requester.id, chat)
        found = await self.state.read(key)
        text = activity.text or ""
        if found is None:
            if is_approval_request(text):
                return "このチャットに承認できる会議候補がありません。送信していません。"
            return ""

        row, etag = found
        if (row["agent"] != graph.agent or row["owner_id"] != requester.id
                or row["key"] != key or row["reference"]["conversation"]["id"] != chat
                or not re.fullmatch(r"m-[0-9a-f]{12}", row["id"])):
            raise ValueError("Meeting state belongs to another requester, chat or hired agent.")
        intent = semantic_intent.current_intent()
        check = intent is not None and intent.meeting_decision == "check"
        if check:
            correct_id = matches_proposal(text, row)
            if (not correct_id or row["stage"] != "manual-waiting"
                    or row.get("manual") is not True):
                return "このチャットに手動確認待ちの会議依頼がありません。招待していません。"
            if iso_now() > moment(row["expires"]):
                return "会議候補の有効期限が切れました。招待していません。候補を取り直してください。"
            if row["graph_assist"] != graph.graph_assist:
                return "実行設定が変わったため、招待していません。候補を取り直してください。"
            await graph.verify_chat(chat, requester.id)
            await graph.verify_chat(row["target_chat"], row["participant"])
            replies = await graph.replies(row)
            if not replies:
                return "相手の候補回答はまだ確認できません。招待せず、手動確認待ちのままです。"
            claimed = {**row, "stage": "booking"}
            if not await self.state.save(key, claimed, etag):
                return "別の処理が更新したため、重複招待していません。"
            stage, detail, event_id = await self.complete(graph, row)
            await self.finish(row, stage, event_id)
            return detail
        if result := await self.approve(graph, key, row, etag, text, activity.id):
            return result
        if is_approval_request(text):
            return "会議の識別子がこのチャットの候補と一致しません。送信していません。"
        return ""

    async def resolve_pending(self, graph: MeetingGraph, activity, requester) -> str:
        key = bucket_key(requester.id, activity.conversation.id)
        found = await self.state.read(key)
        intent = semantic_intent.current_intent()
        query = intent.meeting_participant.strip() if intent is not None else ""
        if not (found and found[0]["stage"] == "needs-participant"
                and found[0]["agent"] == graph.agent and iso_now() <= moment(found[0]["expires"])
                and found[0]["owner_id"] == requester.id and found[0]["key"] == key
                and found[0]["reference"]["conversation"]["id"] == activity.conversation.id
                and query and query.casefold() in (activity.text or "").casefold()):
            return ""
        row, etag = found
        await graph.verify_chat(activity.conversation.id, requester.id)
        return await self.resolve_proposal(graph, row, etag, query)

    async def prepare_tool_call(self, graph: MeetingGraph, activity, requester,
                                images: list, zone: str, params: PrepareMeeting) -> str | ToolResult:
        try:
            return await self.prepare(graph, activity, requester, images, zone, params)
        except BaseExceptionGroup as errors:
            if errors.subgroup(lambda exc: not isinstance(exc, (BaseExceptionGroup, *FAILURES))):
                raise
            code = "directory-transport"
        except FAILURES as error:
            code = meeting_failure_code(error)
        logger.warning("Meeting proposal could not be prepared: outcome=%s", code)
        return ToolResult(
            result_type="failure", error=code,
            text_result_for_llm="会議の候補を検証できませんでした。誰にも打診も招待もしていません。",
        )

    async def prepare(self, graph: MeetingGraph, activity, requester, images: list,
                      zone: str, params: PrepareMeeting) -> str:
        text, chat = activity.text or "", activity.conversation.id
        query = params.person.strip()
        if not query or query.casefold() not in text.casefold():
            return "相手を推測できません。相手の名前または社内アドレスを、会議調整の依頼に含めてください。"
        key = bucket_key(requester.id, chat)
        found = await self.state.read(key)
        if found and found[0]["activity_id"] == activity.id:
            if found[0]["stage"] == "proposed":
                return offer(found[0])
            if found[0]["stage"] == "needs-participant":
                return "この依頼の相手を一意に確認できませんでした。相手名のみ返信してください。"
            return "この会議依頼は処理済みです。"
        if found and (found[0]["stage"] in {"sending", "booking", "preparing"} or
                      (found[0]["stage"] in {"registering", "waiting", "manual-waiting"}
                       and iso_now() <= moment(found[0]["next_run"]) + GRACE)):
            return f"{found[0]['id']} が処理中です。新たな打診は送信していません。"
        if requires_material(text) or images:
            logger.warning("Meeting materials blocked: outcome=workiq-materials-unverified")
            return "会議資料の Work IQ による保存・共有は未対応です。資料を外して打診・招待することはしません。"
        if len(images) > 3:
            raise ValueError("At most three generated meeting images can be carried forward.")
        await graph.verify_chat(chat, requester.id)
        start, end = params.start.astimezone(timezone.utc), params.end.astimezone(timezone.utc)
        zone_info = ZoneInfo(zone)
        if (start < iso_now() - timedelta(days=1) or end > iso_now() + timedelta(days=7)
                or not timedelta(0) < end - start <= timedelta(days=1) or (end - start) % INTERVAL
                or start.astimezone(zone_info).date() != (end - timedelta(seconds=1)).astimezone(zone_info).date()
                or start.minute % 5 or start.second or start.microsecond):
            raise ValueError("Choose a five-minute aligned search window within one local day and the next seven days.")
        request_id = f"m-{uuid4().hex[:12]}"
        row = {
            "id": request_id, "key": key, "stage": "preparing", "agent": graph.agent,
            "owner_id": requester.id, "owner_email": requester.email, "subject": params.subject.strip(),
            "online": params.online, "zone": zone, "activity_id": activity.id, "graph_assist": graph.graph_assist,
            "natural_approval": not bool(found),
            "search_start": start.isoformat(), "search_end": end.isoformat(), "duration": params.duration_minutes // 5,
            "reference": activity.get_conversation_reference().model_dump(mode="json", by_alias=True, exclude_none=True),
            "expires": (iso_now() + timedelta(minutes=15)).isoformat(), "materials": [],
        }
        if not row["subject"] or not await self.state.save(key, row, found[1] if found else None):
            raise ValueError("The meeting proposal could not be saved.")
        snapshot = await self.state.read(key)
        if not snapshot or snapshot[0] != row:
            raise ValueError("The meeting draft changed before storing materials.")
        materials = []
        try:
            for index, (image, content_type) in enumerate(images, 1):
                materials.append(await graph.store_material(request_id, index, image, content_type))
        except FAILURES:
            audit(row, "material-upload-failed")
            await self.state.save(key, {**row, "stage": "prepare-failed", "materials": materials}, snapshot[1])
            raise
        pending = {**row, "stage": "needs-participant", "materials": materials}
        if not await self.state.save(key, pending, snapshot[1]):
            raise ValueError("The meeting's materials could not be committed.")
        confirmed = await self.state.read(key)
        if not confirmed or confirmed[0] != pending:
            raise ValueError("The pending meeting draft could not be verified.")
        return await self.resolve_proposal(graph, pending, confirmed[1], query)

    async def resolve_proposal(self, graph: MeetingGraph, row: dict, etag: str, query: str) -> str:
        if row["graph_assist"] != graph.graph_assist:
            raise ValueError("Meeting execution settings changed since preparation.")
        try:
            people = await search_internal_people(graph.work_iq_token, graph.agent, query, 10, require_complete=True)
        except BaseExceptionGroup as errors:
            if errors.subgroup(lambda exc: not isinstance(exc, (BaseExceptionGroup, *FAILURES))):
                raise
            raise ValueError("Work IQ directory results could not be verified.") from None
        if len(people) != 1:
            audit(row, "participant-unresolved")
            return "Work IQで相手を一意に確認できませんでした。相手名のみ返信してください。打診・招待は未実施です。"
        person = people[0]
        participant = str(UUID(person["id"]))
        address = (person["mail"] or person["userPrincipalName"]).strip().casefold()
        domains = {v.strip().casefold() for v in os.getenv("ORGANIZATION_INTERNAL_DOMAINS", "").split(",")}
        if (participant in {graph.agent, row["owner_id"]}
                or not re.fullmatch(r"[^@\s]+@[^@\s]+", address) or address.rpartition("@")[2] not in domains):
            raise ValueError("The meeting participant is not an eligible internal employee.")
        addresses = [row["owner_email"], address]
        start, end = moment(row["search_start"]), moment(row["search_end"])
        view = await graph.free(addresses, start, end)
        duration = row["duration"]
        slots = []
        index = 0
        while index + duration <= len(view) and len(slots) < 3:
            candidate = start + INTERVAL * index
            if candidate > iso_now() + WAIT + GRACE and view[index:index + duration] == "0" * duration:
                slots.append([candidate.isoformat(), (candidate + INTERVAL * duration).isoformat()])
                index += duration
            else:
                index += 1
        if not slots:
            return "両者の共通空きが見つかりませんでした。打診や予約はしていません。"
        row = {**row, "stage": "proposed", "slots": slots, "addresses": addresses,
               "query": query, "name": person["displayName"], "participant": participant}
        if not await self.state.save(row["key"], row, etag):
            raise ValueError("The meeting proposal was changed before it could be saved.")
        audit(row, "both-available")
        audit(row, "workiq-free-busy-verified")
        await self.record(row, "proposed")
        return offer(row)

    async def _waiting_deadline(self, key: str) -> tuple[dict, str] | None:
        if os.getenv("MEETING_COORDINATION_MANUAL_ONLY", "").strip().lower() not in {"", "false"}:
            return None
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            return None
        found = await self.state.read(key)
        if not found:
            return None
        row, etag = found
        if row["stage"] != "waiting" or iso_now() < moment(row["next_run"]):
            return None
        return row, etag

    async def pending_routine(self, key: str, request_id: str) -> dict | None:
        found = await self._waiting_deadline(key)
        return found[0] if found and found[0]["id"] == request_id else None

    async def pending_deadline(self, key: str, token: str) -> tuple[dict, str] | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32}", token):
            return None
        found = await self._waiting_deadline(key)
        return found if found and secrets.compare_digest(found[0]["run_token"], token) else None

    async def claim(self, key: str, token: str, chat: str, agent: str) -> dict | None:
        found = await self.pending_deadline(key, token)
        if not found:
            return None
        row, etag = found
        if row["agent"] != agent or row["reference"]["conversation"]["id"] != chat:
            return None
        claimed = {**row, "stage": "booking", "next_run": None}
        return row if await self.state.save(key, claimed, etag) else None

    async def complete(self, graph: MeetingGraph, row: dict) -> tuple[str, str, str]:
        manual = row.get("manual") is True
        limit = moment(row["expires"]) if manual else moment(row["next_run"]) + GRACE
        if iso_now() > limit:
            return "timer-late", "期限後の実行が遅れたため、自動招待していません。", ""
        if row["graph_assist"] != graph.graph_assist:
            return "route-changed", "実行設定が変わったため、自動招待していません。", ""
        await graph.verify_chat(row["reference"]["conversation"]["id"], row["owner_id"])
        await graph.verify_chat(row["target_chat"], row["participant"])
        replies = await graph.replies(row)
        audit(row, "workiq-replies-verified")
        if len(replies) > 1 or None in replies:
            return "reply-needs-review", "相手の返信がありました。候補が確定できないため、自動招待していません。", ""
        choice = next(iter(replies)) if replies else (0 if manual else row["fallback"])
        if choice is None or not 1 <= choice <= len(row["slots"]):
            return "no-approved-slot", "確認できた返信や承認済みの候補がないため、招待していません。", ""
        audit(row, "reply-verified" if replies else "no-reply-verified")
        start, end = map(moment, row["slots"][choice - 1])
        if start <= iso_now() or set(await graph.free(row["addresses"], start, end)) != {"0"}:
            return "slot-no-longer-free", "空き状況が変わったため、招待していません。", ""
        links = [
            await graph.share_material(item, {row["owner_id"], row["participant"]})
            for item in row["materials"]
        ]
        if links:
            audit(row, "materials-verified")
        # Check again after OneDrive operations; any late or ambiguous reply stops the fallback.
        if (await graph.replies(row) != replies or start <= iso_now()
                or set(await graph.free(row["addresses"], start, end)) != {"0"}):
            return "conditions-changed", "相手からの返信または時刻の条件が変わったため、招待していません。", ""
        if iso_now() > limit:
            return "timer-late", "期限後の実行が遅れたため、自動招待していません。", ""
        event_id = await graph.invite(row, start, end, links)
        audit(row, "workiq-invite-verified")
        return "invite-verified", (
            f"候補{choice}で、依頼者と相手の2名への会議招待を Work IQ で作成・確認しました。"
            + ("相手の出欠は未回答です。" if not replies else "Teams での候補回答と招待への出欠は別です。")
            + (f"参加者限定の資料リンク {len(links)} 件は招待本文にあります。" if links else "")
        ), event_id

    async def finish(self, row: dict, stage: str, event_id: str) -> None:
        found = await self.state.read(row["key"])
        if not found or found[0]["id"] != row["id"] or found[0]["stage"] != "booking":
            raise RuntimeError("The claimed meeting state was lost.")
        if not await self.state.save(
            row["key"], {**found[0], "stage": stage, "event_id": event_id, "run_token": ""}, found[1],
        ):
            raise RuntimeError("The meeting result was not persisted.")
        await self.record(row, stage, scheduled=row.get("manual") is not True)
