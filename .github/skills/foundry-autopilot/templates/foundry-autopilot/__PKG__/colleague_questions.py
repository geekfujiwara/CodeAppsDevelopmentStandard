"""Correlate a colleague's natural reply with a verified Teams question."""
from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx

from .calendar_writes import CalendarWriteBlocked
from .conversation_assets import plain
from .daily_report import DailyReports
from .durable_tasks import TaskLedger
from .incoming_files import has_files
from .meeting_graph import MeetingGraph, moment
from .private_transport import private_transport
from .schedules import Conflict, StateStoreRows
from .semantic_intent import authorize_write, current_context, source_instruction_is_unquoted
from .work_iq_tools import WORK_IQ_SCOPE, WorkIQFailure

logger = logging.getLogger(__name__)
UNCONFIRMED = "Teams の処理結果を確認できませんでした。重複を避けるため、自動で再送しません。"
QUESTION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["recipient", "question"],
    "properties": {"recipient": {"type": "string"}, "question": {"type": "string"}},
}
ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["answer"],
    "properties": {"answer": {"type": "boolean"}},
}
CONTEXTUAL_ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["message_id", "body", "approval", "recipient"],
    "properties": {"message_id": {"type": "string"}, "body": {"type": "string"},
                   "approval": {"type": "string"}, "recipient": {"type": "string"}},
}


@dataclass(frozen=True)
class RequestOrigin:
    requester: str
    return_chat: str
    anchors: tuple[str, ...]
    topic: str


@dataclass(frozen=True)
class Answer:
    message_id: str
    body: str
    approved_recipient: str = ""


def _pending_origin(row: dict | None, *, participant: str, chat: str, received: datetime,
                    now: datetime, topic: str) -> RequestOrigin | None:
    if not row or row.get("state") != "waiting" or row.get("participant") != participant or row.get("target_chat") != chat:
        return None
    if moment(row["expires"]) <= now or received < moment(row["sent_at"]):
        return None
    return RequestOrigin(row["requester"], row["return_chat"], (row["sent_id"],), topic)


async def _clarification_sources(questions: ColleagueQuestions, *, found: dict | None, task_ledger: TaskLedger | None,
                                 credential, participant: str, chat: str, received: datetime,
                                 now: datetime) -> list[RequestOrigin]:
    from .daily_report import hosted_report_rows

    report_rows = hosted_report_rows(credential)
    try:
        report = await report_rows.get(questions._key(participant))
    finally:
        await report_rows.close()
    sources = []
    for row, topic in ((report[0] if report else None, "The pending daily report request"),
                       (found, found["question"] if found else "")):
        origin = _pending_origin(row, participant=participant, chat=chat, received=received, now=now, topic=topic)
        if origin is not None:
            sources.append(origin)
    if task_ledger is not None:
        sources.extend(RequestOrigin(**value) for value in await task_ledger.clarification_sources(
            participant=participant, chat=chat, agent=questions.teams.agent,
            tenant=questions.teams.tenant, received_at=received,
        ))
    return sources


class ColleagueQuestions(DailyReports):
    def key(self, participant: str) -> str:
        return "question-" + self._key(participant)

    async def ask_question(self, sender, chat: str, message_id: str, recipient: str,
                           question: str, now: datetime, *, origin: RequestOrigin | None = None) -> str:
        if origin is not None:
            participant, name = origin.requester, recipient
        else:
            target = await self._resolve_recipient(sender, recipient)
            if target is None:
                return "相手を一人に特定できませんでした。まだ送っていません。"
            participant, name = target
        key = self.key(participant)
        pending = await self.rows.get(key)
        if (pending and moment(pending[0]["expires"]) > now
                and pending[0]["state"] != "delivered"):
            return "この相手には未解決の質問があります。新しい質問は送っていません。"
        row = {"requester": sender.id, "return_chat": chat, "participant": participant,
               "question": question, "expires": (now + timedelta(days=1)).isoformat(),
               "state": "sending"}
        source = hashlib.sha256(f"{self.key(sender.id)}|{chat}|{message_id}".encode()).hexdigest()
        try:
            await self.rows.create(f"question-source-{source}", {"state": "reserved"})
            if pending:
                await self.rows.put(key, row, pending[1])
            else:
                await self.rows.create(key, row)
        except Conflict:
            return "質問の重複を防ぐため、新たな送信はしていません。"
        saved = await self.rows.get(key)
        if not saved or saved[0] != row or not saved[1]:
            raise RuntimeError("The question reservation could not be verified.")
        body = (
            f"{sender.name}さんからの質問です。\n\n{question}\n\n"
            f"このチャットで答えていただければ、{sender.name}さんにお伝えします。"
        )
        if origin is not None:
            target_chat = origin.return_chat
            sent_id, sent_at = await self.teams.post_chat_message(target_chat, body)
        else:
            target_chat, sent_id, sent_at = await self.teams.ask(row, body)
        await self.rows.put(key, {
            **row, "target_chat": target_chat, "sent_id": sent_id,
            "sent_at": sent_at.isoformat(), "state": "waiting",
        }, saved[1])
        return f"{name}さんに質問を送りました。回答が届いたらお伝えします。"

    async def forward(self, sender, key: str, row: dict, etag: str,
                      message_id: str, text: str, *, confirmation_id: str = "", approved_recipient: str = "") -> str:
        roster = await self.teams.verify_chat(row["return_chat"], row["requester"])
        if confirmation_id:
            profile = next(member for member in roster if member["userId"] == row["requester"])
            name = str(profile.get("displayName") or "").casefold()
            identifiers = {name, *name.split(), str(profile.get("email") or "").casefold()}
            if not approved_recipient or approved_recipient.casefold() not in identifiers:
                return "先ほどの回答をこの相手に送る依頼と確認できなかったため、まだ送っていません。"
        claimed = {**row, "state": "delivering", "reply_id": message_id}
        if confirmation_id:
            claimed["confirmation_id"] = confirmation_id
        try:
            await self.rows.put(key, claimed, etag)
        except Conflict:
            return UNCONFIRMED
        saved = await self.rows.get(key)
        if not saved or saved[0] != claimed or not saved[1]:
            raise RuntimeError("The answer reservation could not be verified.")
        posted = await self.teams.work_iq_entity(
            "create_entity", "parentUrl", f"/chats/{quote(row['return_chat'], safe='')}/messages",
            {"body": {"contentType": "text",
                      "content": f"{sender.name}さんからの回答です。\n\n{text}"}}, 201,
        )
        if (not isinstance(posted.get("id"), str) or not posted["id"]
                or ((posted.get("from") or {}).get("user") or {}).get("id") != self.teams.agent):
            raise ValueError("Teams did not confirm delivery as the hired agent.")
        await self.rows.put(key, {**claimed, "state": "delivered", "delivery_id": posted["id"]}, saved[1])
        return "回答を依頼者の Teams チャットに届けました。ありがとうございます。"

    async def verify_question_post(self, row: dict, history: tuple[dict, ...]) -> None:
        sent_at = moment(row["sent_at"])
        question = " ".join(row["question"].split())
        if any(item.get("message_id") == row["sent_id"] and item["role"] == "assistant"
               and moment(item["sent_at"]) == sent_at and question in " ".join(item["content"].split())
               for item in history):
            return
        path = f"/chats/{quote(row['target_chat'], safe='')}/messages/{quote(row['sent_id'], safe='')}"
        post = await self.teams.work_iq_fetch(path)
        sender = ((post.get("from") or {}).get("user") or {}).get("id")
        content = (post.get("body") or {}).get("content")
        if (post.get("id") != row["sent_id"] or sender != self.teams.agent or post.get("messageType") != "message"
                or post.get("deletedDateTime") or post.get("lastEditedDateTime")
                or not isinstance(post.get("createdDateTime"), str) or moment(post["createdDateTime"]) != sent_at
                or not isinstance(content, str) or question not in plain(content)):
            raise ValueError("The original question post did not match the recorded delivery.")


async def _contextual_answer(semantic, row: dict, *, current_id: str, text: str, received: datetime) -> Answer | None:
    sent_at = moment(row["sent_at"])
    decision = await semantic.interpret(
        "Match an answer to the one verified pending question. A short current answer can belong to that "
        "question even if unrelated updates intervened. Use it only when the subject is unambiguous. "
        "If the current user explicitly asks to return an earlier answer to a named person, select only their "
        "exact answer from verified history after the question was sent. Copy its message_id, the exact unquoted "
        "current instruction as approval, and the person's name as it appears in that approval, without honorifics. "
        "Do not copy assistant replies, quotes, unrelated or sensitive text, or send when the "
        "answer is withheld or could respond to another subject. For a current answer set message_id to current_id, "
        "copy the entire current answer as body and leave approval and recipient empty. Return empty fields if uncertain.",
        {"question": row["question"], "sent_at": row["sent_at"], "current_id": current_id,
         "current": text, "history": semantic.history}, CONTEXTUAL_ANSWER_SCHEMA,
    )
    message_id, body, approval, recipient = (decision.get(key) for key in ("message_id", "body", "approval", "recipient"))
    if not isinstance(message_id, str) or not isinstance(body, str) or not isinstance(approval, str) or not isinstance(recipient, str):
        raise ValueError("Invalid contextual answer.")
    if not message_id or not body.strip():
        return None
    if message_id == current_id:
        return Answer(message_id, body) if body == text.strip() and source_instruction_is_unquoted(text, body) else None
    if not recipient.strip() or recipient not in approval or not source_instruction_is_unquoted(text, approval):
        return None
    sources = [item for item in semantic.history if item["role"] == "user" and item.get("message_id") == message_id
               and sent_at <= moment(item["sent_at"]) < received and source_instruction_is_unquoted(item["content"], body)]
    return Answer(message_id, body, recipient) if len(sources) == 1 else None


def colleague_question_tool(activity, sender, text: str, last_message: str, *, token, credential,
                            domains: set[str], task_ledger: TaskLedger | None = None):
    from copilot.tools import ToolResult

    from .copilot_brain import bound_operation_tool

    async def perform():
        result = await process_question_turn(
            activity, sender, text, last_message, token=token, credential=credential, domains=domains,
            task_ledger=task_ledger,
        )
        if result == UNCONFIRMED:
            return ToolResult(result_type="failure", error="colleague-delivery-unverified", text_result_for_llm=result)
        return result

    return bound_operation_tool(
        "process_colleague_question", perform,
        "Ask a colleague the current user's question and track their answer, or return the current "
        "speaker's contextual short answer to a uniquely verified pending question. "
        "A verified internal speaker can authorize their own question to a named colleague "
        "without team membership or a registered original request. "
        "When a colleague asks to check a detail with the original requester of their pending work, "
        "including a short approval of a prior proposal, use this scoped route; the user need not repeat the name. "
        "Use even for a short phrase without an explicit delivery instruction if it may answer a pending question. "
        "Use it when the speaker explicitly asks to return an earlier answer after another topic or update intervened. "
        "The tool verifies requester, participant, chat, source message, consent and duplicate delivery.",
    )


async def process_question_turn(activity, sender, text: str, last_message: str, *, run=None, token, credential,
                                domains: set[str], task_ledger: TaskLedger | None = None) -> str | None:
    semantic = current_context()
    if semantic is None or has_files(activity) or not text.strip() or len(text) > 4000:
        return None
    pointer = getattr(activity, "reply_to_id", None) or last_message
    now = datetime.now(timezone.utc)
    received = getattr(activity, "timestamp", None)
    if (not activity.id or not isinstance(received, datetime) or received.tzinfo is None
            or not now - timedelta(minutes=15) <= received <= now + timedelta(minutes=1)):
        return None
    chat = activity.conversation.id
    agent = os.environ["AGENTIC_USER_ID"]
    tenant = os.environ["CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID"]
    rows = StateStoreRows(credential, name="teammate-colleague-questions", ttl=172800)
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
            questions = ColleagueQuestions(rows, MeetingGraph(http, agent, tenant, ""), domains=domains)
            key = questions.key(sender.id)
            found = await rows.get(key)
            if found:
                row, etag = found
                if (row["participant"] == sender.id and row.get("target_chat") == chat
                        and moment(row["expires"]) > now and received >= moment(row["sent_at"])):
                    if activity.id in {row.get("reply_id"), row.get("confirmation_id")}:
                        return "この回答は送信済みです。" if row["state"] == "delivered" else UNCONFIRMED
                    explicit_reply = getattr(activity, "reply_to_id", None)
                    if (row["state"] in {"waiting", "delivering", "delivered"}
                            and (not explicit_reply or explicit_reply == row["sent_id"])):
                        async def deliver() -> str | None:
                            selected = None
                            if row["state"] == "waiting" and row["sent_id"] == pointer:
                                verdict = await semantic.interpret(
                                    "Return answer=true only if the entire current message is a direct, unambiguous answer "
                                    "to the authorized question from the identified requester. Short answers such as a dish "
                                    "name count. Do not forward greetings, unrelated requests, quotes of others, sensitive "
                                    "information, or anything the sender does not intend to share. If uncertain, return false.",
                                    {"question": row["question"], "current": text}, ANSWER_SCHEMA,
                                )
                                if verdict.get("answer") is True:
                                    selected = Answer(activity.id, text)
                            recovered = selected is None
                            if recovered:
                                selected = await _contextual_answer(
                                    semantic, row, current_id=activity.id, text=text, received=received,
                                )
                            if selected is None:
                                return None
                            if row["state"] == "delivered":
                                return "この質問の回答は送信済みです。再送はしていません。"
                            if row["state"] == "delivering":
                                return UNCONFIRMED
                            questions.teams.work_iq_token = await token(WORK_IQ_SCOPE)
                            if not questions.teams.work_iq_token:
                                raise ValueError("Work IQ token unavailable.")
                            async with private_transport():
                                if recovered:
                                    await questions.teams.verify_chat(chat, sender.id)
                                    await questions.verify_question_post(row, semantic.history)
                                return await questions.forward(
                                    sender, key, row, etag, selected.message_id, selected.body,
                                    confirmation_id=activity.id if selected.message_id != activity.id else "",
                                    approved_recipient=selected.approved_recipient,
                                )

                        result = await run("return_colleague_answer", deliver, conversation_id=chat) if run else await deliver()
                        if result is not None:
                            return result
            async def submit() -> str | None:
                proposal = await semantic.interpret(
                    "Extract only a request to ask one colleague one question on the current user's behalf. "
                    "A short affirmative request can authorize a question with a unique recipient and subject established "
                    "in the verified same-chat history. History alone, a hypothetical, a draft request, or an answer is "
                    "never authorization. Copy the recipient's name, without honorifics, from the current request or "
                    "from the unique question the user is asking to send from verified history. Include that name "
                    "even if the previous assistant said it had not sent the question, or described the person as "
                    "the original requester of a report. A role without a specific person is not a name: then leave "
                    "recipient empty. Do not broaden to report submission, meeting coordination, or a one-way "
                    "message. Return empty strings when not applicable or the question itself is ambiguous.",
                    {"current": text, "history": semantic.history}, QUESTION_SCHEMA,
                )
                recipient, question = proposal.get("recipient"), proposal.get("question")
                if (not isinstance(recipient, str)
                        or not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000):
                    return None
                recipient = recipient.strip()
                question = question.strip()
                named_in_context = bool(recipient and any(recipient in content for content in (
                    text, *(item["content"] for item in semantic.history),
                )))
                contextual_recipient = not recipient or recipient not in text
                if contextual_recipient:
                    origins = await _clarification_sources(
                        questions, found=found[0] if found else None, task_ledger=task_ledger,
                        credential=credential, participant=sender.id, chat=chat, received=received, now=now,
                    )
                    explicit = getattr(activity, "reply_to_id", None)
                    anchored = [origin for origin in origins if explicit and explicit in origin.anchors]
                    if anchored or (explicit and explicit != last_message):
                        if not anchored:
                            logger.info("Colleague clarification not sent: reply does not match an active request")
                            return "返信先の投稿が受付中の依頼と一致しません。まだ送っていません。"
                        origins = anchored
                    if not origins:
                        logger.info("Colleague clarification source not found in current chat")
                        if not named_in_context:
                            return "質問の宛先を特定できなかったため、まだ送っていません。送り先の名前を教えてください。"
                    if len(origins) > 1:
                        return "確認先を一つに絞れませんでした。どの依頼についてか教えてください。まだ送っていません。"
                    if origins:
                        origin = origins[0]
                        if not origin.return_chat or not origin.requester or origin.requester in {agent, sender.id}:
                            raise ValueError("The clarification destination is not the tracked requester.")
                        questions.teams.work_iq_token = await token(WORK_IQ_SCOPE)
                        if not questions.teams.work_iq_token:
                            return "Work IQ の委任接続を確認できないため、まだ質問は送っていません。"
                        async with private_transport():
                            await questions.teams.verify_chat(chat, sender.id)
                            roster = await questions.teams.verify_chat(origin.return_chat, origin.requester)
                            profile = next(member for member in roster if member["userId"] == origin.requester)
                            name = str(profile.get("displayName") or "依頼元の方")
                            identifiers = {name.casefold(), *name.casefold().split(),
                                           str(profile.get("email") or "").casefold()}
                            if recipient and recipient.casefold() not in identifiers:
                                return "確認先の名前が台帳の依頼元と一致しません。まだ送っていません。"
                            if not await authorize_write("clarify_original_request", {
                                "recipient": name, "question": question, "registered_request": origin.topic,
                            }):
                                return "依頼元に確認する内容が今回の依頼と一致しなかったため、まだ送っていません。"
                            logger.info("Colleague clarification bound to verified original requester")
                            return await questions.ask_question(sender, chat, activity.id, name, question, now, origin=origin)

                if not named_in_context:
                    return None
                if not await authorize_write("ask_colleague_and_return_answer", {
                    "recipient": recipient, "question": question,
                }):
                    return "この質問の送信を確認できなかったため、まだ送っていません。"
                questions.teams.work_iq_token = await token(WORK_IQ_SCOPE)
                if not questions.teams.work_iq_token:
                    return "Work IQ の委任接続を確認できないため、まだ質問は送っていません。"
                async with private_transport():
                    await questions.teams.verify_chat(chat, sender.id)
                    return await questions.ask_question(sender, chat, activity.id, recipient, question, now)

            return await run("ask_colleague_question", submit, conversation_id=chat) if run else await submit()
    except (httpx.HTTPError, CalendarWriteBlocked, WorkIQFailure, Conflict, OSError, RuntimeError, ValueError) as error:
        logger.warning("Colleague question processing unconfirmed: %s", type(error).__name__)
        return UNCONFIRMED
    finally:
        await rows.close()
