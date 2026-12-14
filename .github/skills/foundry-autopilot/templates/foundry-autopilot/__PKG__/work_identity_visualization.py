"""Collect bounded Work IQ evidence for an audience already on the source ACL."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx
import httpx2
from azure.core.exceptions import AzureError
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from .private_transport import private_transport
from .profile_photo import GRAPH, GRAPH_SCOPE, GraphToken, read_profile_photo
from .teams_notice import AgentChatError, read_chat_roster
from .work_iq_tools import WORK_IQ_ENDPOINT, WORK_IQ_SCOPE
if TYPE_CHECKING:
    from .persona_image import PersonaImage

logger = logging.getLogger(__name__)
SKILL_NAME = "work-identity-visualization"
CHAT_LIMIT = 100
SOURCE_LIMIT = 8
MESSAGE_LIMIT = 10
PAGE_LIMIT = 3
MESSAGE_PAGE_LIMIT = 12
PEOPLE_LIMIT = 6
Mode = Literal["persona", "graph", "team-graph"]
Fetch = Callable[[str], Awaitable[dict[str, Any]]]
Stage = Callable[[str], None]
PersonaGenerator = Callable[["Snapshot"], Awaitable["PersonaImage"]]
_GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_CHAT = re.compile(r"19:[a-z0-9_.:@-]{1,240}", re.I)
_UPN = re.compile(r"[^@\s/?#\\]+@([a-z0-9.-]+)", re.I)
_CREATION = re.compile(r"(?:作成|生成|出力|可視化|視覚化)して|作って|描いて|画像にして|図にして|"
                       r"\b(?:create|draw|generate|make|render|visuali[sz]e)\b", re.I)
_GRAPH = re.compile(r"ナレッジグラフ|knowledge graph", re.I)
_TEAM = re.compile(r"チーム|team\b", re.I)
_PERSONA = re.compile(r"インフォグラフィック|persona sketch|infographic|働き方|仕事の全体像", re.I)
_SELF = re.compile(r"あなた|自分自身|\bautopilot\b|persona sketch|\byour(?:self| work| role| day)\b", re.I)
_DAILY_WORK = r"(?:普段の仕事|日々の仕事|いつもの仕事|毎日の仕事|どんな仕事を(?:している|してる|してきた)か|働き方)"
_SINGLE_IMAGE = r"(?:を|って)?\s*(?:[1１一]\s*枚(?:の)?\s*)?(?:画像|イラスト|絵|図)(?:にして|を(?:作って|作成して|生成して|描いて))"
_WORK_IMAGE = re.compile(_DAILY_WORK + r"[^。.!?\n]{0,24}" + _SINGLE_IMAGE)
_ENGLISH_DAILY_WORK = re.compile(r"\byour (?:day[- ]to[- ]day|daily|everyday|usual) work\b", re.I)
_ENGLISH_IMAGE = re.compile(r"\b(?:image|picture|illustration)\b", re.I)
_TOPICS = {
    "開発・設計": r"開発|実装|設計|デプロイ|\b(?:deploy|code|api)\b",
    "試験・改善": r"テスト|検証|改善|障害|フィードバック|\b(?:test|review|feedback)\b",
    "会議・調整": r"会議|日程|議事録|予定|\b(?:meeting|schedule)\b",
    "資料・ナレッジ": r"資料|ナレッジ|手順|提案書|\b(?:document|powerpoint|slides)\b",
    "調査・分析": r"調査|分析|集計|評価|\b(?:research|analysis|metrics)\b",
}
_PRACTICES = {
    "根拠・出典": r"出典|根拠|一次情報|\b(?:evidence|citations?)\b",
    "確認・検証": r"確認した|検証した|読み戻し|照合|\b(?:verified|validated)\b",
    "権限・共有範囲": r"閲覧権|共有範囲|承認を(?:得|取)|\b(?:permissions|access scope)\b",
}


def requested_modes(text: str) -> tuple[Mode, ...]:
    world = is_world_request(text)
    if world:
        return ("graph",) if re.search(r"動的|インタラクティブ|HTML|\binteractive\b", text, re.I) else ("persona",)
    english_work_image = bool(_ENGLISH_DAILY_WORK.search(text) and _ENGLISH_IMAGE.search(text))
    graph_request = bool(_GRAPH.search(text) and _CREATION.search(text))
    team_graph = bool(graph_request and (_TEAM.search(text) or is_concise_team_graph_request(text)))
    named = _agent_name_pattern()
    if not (team_graph or english_work_image or _SELF.search(text) or re.search(named, text, re.I)):
        return ()
    modes: list[Mode] = []
    if _WORK_IMAGE.search(text) or (_CREATION.search(text) and (_PERSONA.search(text) or english_work_image)):
        modes.append("persona")
    if team_graph:
        modes.append("team-graph")
    elif _GRAPH.search(text) and _CREATION.search(text):
        modes.append("graph")
    return tuple(modes)


def _agent_name_pattern() -> str:
    configured = [os.getenv("TEAMMATE_DISPLAY_NAME"), os.getenv("AGENT_DISPLAY_NAME"), os.getenv("AGENT_NAME")]
    names = [re.escape(value.strip()) for value in configured if value and value.strip()]
    return "(?:" + "|".join(names) + ")" if names else r"(?!)"


def _world_subject() -> str:
    return rf"(?:あなた(?:自身)?|自分自身|{_agent_name_pattern()})(?:の|が)(?:見えている|見ている|見える|見てる)世界"


def is_world_request(text: str) -> bool:
    subject = _world_subject()
    return bool(re.search(subject + r"[^。！!？?\n]{0,40}(?:教えて|見せて|描いて|作って|作成して|画像にして|可視化して)", text)
                or re.search(r"\b(?:show|illustrate|visuali[sz]e)\b.{0,30}\byour world\b", text, re.I))


def is_concise_world_request(text: str) -> bool:
    return bool(re.fullmatch(
        _world_subject() + r"(?:を|について)?(?:画像で|一枚の画像で|動的な形式で|HTMLで|インタラクティブに)?"
        r"(?:教えて|見せて|描いて|作って|作成して|画像にして|可視化して)(?:ください|ほしい|くれる)?[。！？!? \s]*",
        text.strip(), re.I,
    ))


def is_concise_persona_request(text: str) -> bool:
    if is_concise_world_request(text):
        return not re.search(r"動的|インタラクティブ|HTML|\binteractive\b", text, re.I)
    return bool(re.fullmatch(
        rf"(?:{_agent_name_pattern()}|あなた自身|あなた|自分自身)の\s*{_DAILY_WORK}{_SINGLE_IMAGE}"
        r"(?:ほしい|欲しい|ください|もらえる(?:かな)?|くれる)?[\s。！!？?]*",
        text.strip(), re.I,
    ))

def is_concise_team_graph_request(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:(?:私(?:たち)?の|自分の|うちの|この)?チームの)?ナレッジグラフを"
        r"(?:作成して|作って|描いて|可視化して)(?:ください|ほしい|欲しい|くれる)?[\s。！!？?]*",
        text.strip(),
    ))


def _ignore_stage(_text: str) -> None:
    pass


class VisualizationError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _identifier(value: Any, pattern: re.Pattern[str]) -> str:
    return value if isinstance(value, str) and pattern.fullmatch(value) else ""


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _instant(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return value if isinstance(value, datetime) and value.utcoffset() is not None else None


def _label(value: Any, limit: int = 80) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c for c in value if not unicodedata.category(c).startswith("C")).split())[:limit]


class _BodyText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _body_text(body: dict) -> str:
    text = body.get("content")
    if not isinstance(text, str):
        return ""
    text = text[:6000]
    if body.get("contentType") == "html":
        parser = _BodyText()
        parser.feed(text)
        parser.close()
        text = " ".join(parser.parts)
    return text.strip()


@dataclass(frozen=True)
class Source:
    chat: str
    history_start: datetime | None
    members: frozenset[str]
    kind: str = "teams"


async def authorized_source(
    client: httpx.AsyncClient, token: str, chat: str, tenant: str, agent: str, requester: str,
    *, destination: bool = False,
) -> Source:
    kind, members = await read_chat_roster(client, token, chat)
    ids: set[str] = set()
    history_start = None
    for member in members:
        identifier = _identifier(member.get("userId"), _GUID).casefold()
        roles = member.get("roles")
        if (not identifier or identifier in ids
                or str(member.get("tenantId") or "").casefold() != tenant
                or not isinstance(roles, list)
                or any(role not in ("owner", "member") for role in roles)):
            raise VisualizationError("roster-not-internal")
        ids.add(identifier)
        if identifier == requester:
            history_start = _instant(member.get("visibleHistoryStartDateTime"))
    audience = {agent, requester}
    if destination:
        if kind != "oneOnOne" or ids != audience:
            raise VisualizationError("destination-not-private")
    elif kind != "group" or not audience <= ids or history_start is None:
        raise VisualizationError("source-audience-unverified")
    return Source(chat, history_start, frozenset(ids))


async def work_iq_fetch(session: ClientSession, path: str) -> dict:
    result = await session.call_tool("fetch", {"entityUrls": [path]})
    if result.is_error:
        raise VisualizationError("workiq-tool-denied")
    rows = _obj(result.structured_content).get("results")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise VisualizationError("workiq-invalid-response")
    row = rows[0]
    status = row.get("statusCode")
    if status != 200:
        raise VisualizationError(f"workiq-http-{status}" if isinstance(status, int) else "workiq-invalid-response")
    if not isinstance(row.get("data"), dict):
        raise VisualizationError("workiq-invalid-response")
    return row["data"]


@dataclass(frozen=True)
class Person:
    name: str
    role: str = ""
    photo: bytes | None = field(default=None, repr=False)
    photo_status: str = ""
    upn: str = ""


@dataclass(frozen=True)
class Observation:
    source: Source
    message: str
    author: str
    date: datetime
    topics: tuple[str, ...]
    practices: tuple[str, ...] = ()
    excerpt: str = field(default="", repr=False)

    @property
    def link(self) -> str:
        if self.source.kind != "teams":
            return ""
        query = urlencode({"context": json.dumps({"contextType": "chat"}, separators=(",", ":"))})
        return f"https://teams.microsoft.com/l/message/{quote(self.source.chat, safe='')}/{self.message}?{query}"


def observations(
    page: dict, source: Source, start: datetime, end: datetime,
) -> list[Observation]:
    result = []
    seen: set[str] = set()
    lower = max(start, source.history_start) if source.history_start is not None else start
    for record in _collection(page)[:MESSAGE_LIMIT]:
        if (record.get("messageType") != "message" or record.get("deletedDateTime")
                or record.get("policyViolation") or record.get("messagePolicyViolation")
                or record.get("chatId") not in (None, source.chat)):
            continue
        message = record.get("id")
        date = _instant(record.get("createdDateTime"))
        sender = _obj(_obj(record.get("from")).get("user"))
        author = _identifier(sender.get("id"), _GUID).casefold()
        if (not isinstance(message, str) or not re.fullmatch(r"[0-9]{1,24}", message)
                or message in seen or author not in source.members
                or date is None or not lower <= date < end):
            continue
        seen.add(message)
        text = _body_text(_obj(record.get("body")))
        if requested_modes(text) or "Work IQ：Teams" in text:
            continue
        topics = tuple(name for name, pattern in _TOPICS.items() if re.search(pattern, text, re.I))
        practices = tuple(name for name, pattern in _PRACTICES.items() if re.search(pattern, text, re.I))
        result.append(Observation(source, message, author, date, topics, practices, _label(text, 800)))
    return result


def _collection(page: dict) -> list[dict]:
    rows = page.get("value")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise VisualizationError("workiq-invalid-collection")
    return rows


def _next_page(value: Any, resource: str) -> str:
    if not isinstance(value, str):
        raise VisualizationError("workiq-invalid-continuation")
    try:
        parsed = urlsplit(value)
    except ValueError as error:
        raise VisualizationError("workiq-invalid-continuation") from error
    if parsed.scheme or parsed.netloc:
        if (parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com"
                or not parsed.path.startswith("/v1.0/")):
            raise VisualizationError("workiq-invalid-continuation")
        path = parsed.path.removeprefix("/v1.0")
    else:
        path = parsed.path
    if parsed.fragment or unquote(path) != unquote(resource):
        raise VisualizationError("workiq-invalid-continuation")
    return path + ("?" + parsed.query if parsed.query else "")


async def fetch_pages(
    fetch: Fetch, path: str, resource: str, page_size: int, *, page_limit: int = PAGE_LIMIT,
) -> tuple[list[dict], str]:
    records: list[dict] = []
    seen: set[str] = set()
    oversized = False
    for page_index in range(page_limit):
        if path in seen:
            return records, "継続リンク異常"
        seen.add(path)
        try:
            page = await fetch(path)
            rows = _collection(page)
            oversized |= len(rows) > page_size
            records.extend(rows[:page_size])
        except (VisualizationError, MCPError, httpx2.HTTPError) as error:
            if not page_index:
                raise
            logger.warning("Work visualization continuation unavailable: %s", failure_code(error))
            return records, "履歴の途中を取得不可"
        if "@odata.nextLink" not in page:
            return records, "単一ページ件数の上限" if oversized else ""
        next_link = page["@odata.nextLink"]
        if page_index == page_limit - 1:
            return records, "ページ数の上限"
        try:
            path = _next_page(next_link, resource)
        except VisualizationError as error:
            logger.warning("Work visualization continuation rejected: %s", failure_code(error))
            return records, "継続リンク異常"
    raise AssertionError("Page limit must be positive")


def failure_code(error: BaseException) -> str:
    if isinstance(error, (VisualizationError, AgentChatError)):
        return error.code
    if isinstance(error, (httpx.HTTPStatusError, httpx2.HTTPStatusError)):
        return f"http-{error.response.status_code}"
    return type(error).__name__


async def _person(
    fetch: Fetch, client: httpx.AsyncClient, headers: dict, identifier: str, domains: set[str],
    *, own: bool, profile: dict | None = None,
) -> Person:
    if profile is None:
        profile = await fetch(f"/users/{identifier}?$select=id,displayName,userPrincipalName,userType,jobTitle")
    upn = _identifier(profile.get("userPrincipalName"), _UPN)
    name = _label(profile.get("displayName"))
    if (str(profile.get("id") or "").casefold() != identifier or not name or not upn
            or upn.rpartition("@")[2].casefold() not in domains
            or (not own and profile.get("userType") != "Member")):
        raise VisualizationError("directory-identity-unverified")
    try:
        # The verified directory object ID pins the same user even if their UPN changes.
        path = "/me/photo/$value" if own else f"/users/{identifier}/photo/$value"
        data, _ = await read_profile_photo(client, headers, path)
        photo_status = "確認済み"
    except FileNotFoundError:
        data, photo_status = None, "写真未登録"
        logger.info("Work visualization photo unavailable: subject=%s code=http-404", "agent" if own else "colleague")
    except (httpx.HTTPError, ValueError, OSError) as error:
        code = failure_code(error)
        data, photo_status = None, "写真アクセス不可" if code in {"http-401", "http-403"} else "写真取得失敗"
        logger.warning("Work visualization photo unavailable: subject=%s code=%s", "agent" if own else "colleague", code)
    return Person(name, _label(profile.get("jobTitle")), data, photo_status, upn)


@dataclass
class Snapshot:
    agent: str
    people: dict[str, Person]
    observations: list[Observation]
    start: datetime
    end: datetime
    reviewed_sources: int
    incomplete: Counter[str]
    team_manager: str = ""
    team_ids: frozenset[str] = frozenset()
    team_manager_id: str = ""

    @property
    def topics(self) -> Counter[str]:
        return Counter(topic for item in self.observations for topic in item.topics)

    @property
    def own_practices(self) -> dict[str, Observation]:
        evidence: dict[str, Observation] = {}
        for item in self.observations:
            if item.author == self.agent:
                for practice in item.practices:
                    evidence.setdefault(practice, item)
        return evidence

    def citations(self) -> tuple[list[Observation], dict[str, int], dict[str, int]]:
        cited: list[Observation] = []

        def reference(item: Observation) -> int:
            if item not in cited:
                cited.append(item)
            return cited.index(item) + 1

        people = {}
        for person in self.people:
            item = next((item for item in self.observations if item.author == person), None)
            if item is not None:
                people[person] = reference(item)
        themes = {
            theme: reference(next(item for item in self.observations if theme in item.topics))
            for theme in self.topics
        }
        for person in self.people:
            person_topics = Counter(
                topic for item in self.observations if item.author == person for topic in item.topics
            )
            for topic, _ in person_topics.most_common():
                reference(next(
                    item for item in self.observations if item.author == person and topic in item.topics
                ))
        for item in self.own_practices.values():
            reference(item)
        for item in sorted(self.observations, key=lambda item: item.date, reverse=True):
            if item.excerpt and item.author in self.people:
                reference(item)
                if sum(bool(entry.excerpt) for entry in cited) >= 3:
                    break
        if not cited:
            reference(self.observations[0])
        return cited, people, themes


@dataclass
class Collection:
    snapshot: Snapshot
    destination: Source
    sources: list[Source]


async def collect(
    fetch: Fetch, graph: httpx.AsyncClient, token: str, chat: str, tenant: str, agent: str,
    requester: str, domains: set[str], start: datetime, end: datetime,
    *, stage: Stage = _ignore_stage,
    team_members: list[dict] | None = None,
) -> Collection:
    headers = {"Authorization": f"Bearer {token}"}
    me = await graph.get(f"{GRAPH}/me", params={"$select": "id"}, headers=headers)
    me.raise_for_status()
    if str(_obj(me.json()).get("id") or "").casefold() != agent:
        raise VisualizationError("graph-agent-identity")
    destination = await authorized_source(graph, token, chat, tenant, agent, requester, destination=True)
    profile = await fetch("/me?$select=id,displayName,userPrincipalName,jobTitle")
    if str(profile.get("id") or "").casefold() != agent:
        raise VisualizationError("workiq-agent-identity")

    team_ids = frozenset(str(item.get("id") or "").casefold() for item in (team_members or []))
    if team_members is not None and (
        not team_members or not _label(team_members[0].get("displayName"))
        or not all(_GUID.fullmatch(item) for item in team_ids)
    ):
        raise VisualizationError("team-identity-unverified")
    stage("依頼者も読める Teams の会話から、仕事と協業の根拠を探しています。")
    incomplete: Counter[str] = Counter()
    candidates = [destination]
    try:
        listed, gap = await fetch_pages(fetch, "/me/chats", "/me/chats", CHAT_LIMIT)
        if gap:
            incomplete[f"一覧: {gap}"] += 1
        for record in listed:
            identifier = _identifier(record.get("id"), _CHAT)
            if not identifier or record.get("chatType") != "group" or identifier == chat:
                continue
            if any(source.chat == identifier for source in candidates):
                continue
            if len(candidates) >= SOURCE_LIMIT:
                incomplete["調査件数の上限"] += 1
                break
            try:
                candidates.append(await authorized_source(graph, token, identifier, tenant, agent, requester))
            except (VisualizationError, AgentChatError, httpx.HTTPError, ValueError) as error:
                logger.info("Work visualization source excluded: %s", failure_code(error))
                incomplete["共有範囲未確認"] += 1
    except (VisualizationError, MCPError, httpx2.HTTPError) as error:
        logger.warning("Work visualization chat listing unavailable: %s", failure_code(error))
        incomplete["チャット一覧未取得"] += 1

    evidence = []
    seen_messages: set[tuple[str, str]] = set()
    reviewed = 0
    evidence_sources = []
    for source in candidates:
        path = f"/me/chats/{quote(source.chat, safe='')}/messages"
        query = urlencode({"$top": MESSAGE_LIMIT, "$orderby": "createdDateTime desc"})
        try:
            rows, gap = await fetch_pages(
                fetch, f"{path}?{query}", path, MESSAGE_LIMIT, page_limit=MESSAGE_PAGE_LIMIT,
            )
            records = []
            for offset in range(0, len(rows), MESSAGE_LIMIT):
                for item in observations({"value": rows[offset:offset + MESSAGE_LIMIT]}, source, start, end):
                    key = (item.source.chat, item.message)
                    if key not in seen_messages:
                        records.append(item)
                        seen_messages.add(key)
            if source != destination and not any(item.author == agent for item in records):
                incomplete["本人の発言未確認"] += 1
            elif records:
                if team_members is not None:
                    records = [item for item in records if item.author in team_ids]
                evidence.extend(records)
                if records:
                    evidence_sources.append(source)
            reviewed += 1
            if gap:
                incomplete[gap] += 1
        except (VisualizationError, MCPError, httpx2.HTTPError) as error:
            logger.warning("Work visualization history unavailable: %s", failure_code(error))
            incomplete["履歴未取得"] += 1
    if not reviewed:
        raise VisualizationError("workiq-history-unavailable")
    if not evidence and team_members is not None:
        raise VisualizationError("team-evidence-empty")
    if not evidence:
        raise VisualizationError("workiq-evidence-empty")

    stage("確認できた発言者を社員情報と照合し、実際のプロフィール写真を取得しています。")
    own = await _person(fetch, graph, headers, agent, domains, own=True, profile=profile)
    people = {agent: own}
    actors = Counter(item.author for item in evidence if item.author != agent)
    if len(actors) > PEOPLE_LIMIT:
        incomplete["人物表示の上限"] += len(actors) - PEOPLE_LIMIT
    for person_id, _ in actors.most_common(PEOPLE_LIMIT):
        try:
            people[person_id] = await _person(
                fetch, graph, headers, person_id, domains, own=False,
            )
        except (VisualizationError, MCPError, httpx2.HTTPError) as error:
            logger.warning("Work visualization directory identity unavailable: %s", failure_code(error))
            incomplete["人物同定不可"] += 1
    evidence.sort(key=lambda item: item.date, reverse=True)
    return Collection(Snapshot(agent, people, evidence, start, end, reviewed, incomplete,
                               _label(team_members[0].get("displayName")) if team_members else "",
                               team_ids,
                               str(team_members[0].get("id") or "").casefold() if team_members else ""),
                      destination, evidence_sources)


def _request(activity: Any, agent: str, tenant: str) -> tuple[str, str, datetime]:
    conversation = getattr(activity, "conversation", None)
    requester = _identifier(getattr(getattr(activity, "from_property", None), "aad_object_id", ""), _GUID).casefold()
    chat = _identifier(getattr(conversation, "id", ""), _CHAT)
    end = _instant(getattr(activity, "timestamp", None))
    if (getattr(activity, "type", None) != "message"
            or str(getattr(activity, "channel_id", "")).split(":", 1)[0] != "msteams"
            or str(getattr(conversation, "conversation_type", "")).casefold() not in {"personal", "oneonone"}
            or not chat or not requester or requester == agent or not getattr(activity, "id", "")
            or end is None or not _GUID.fullmatch(agent) or not _GUID.fullmatch(tenant)):
        raise VisualizationError("private-teams-only")
    return chat, requester, end.astimezone(timezone.utc)


def failure_reply(code: str) -> str:
    if code.startswith("image-generation-"):
        if code == "image-generation-429":
            return "画像生成の利用上限に達しました。少し待ってから、もう一度頼んでください。自動再送はしません。"
        return "画像生成に失敗したため、図はまだ送っていません。設定やサービスの状態を確認してください。"
    return {
        "invalid-period": "調査期間は直近1〜90日で指定してください。",
        "private-teams-only": "この画像は、私との Teams の1対1チャットで作れます。",
        "delegated-token-unavailable": "私自身の Work IQ またはプロフィール写真の取得に必要な認証を確認できませんでした。",
        "agent-photo-missing": "私の実プロフィール写真が未登録なので、代わりの顔は描かずに止めました。",
        "agent-photo-denied": "私のプロフィール写真を取得する権限が確認できませんでした。",
        "agent-photo-invalid": "私のプロフィール写真を正常な画像として取得できませんでした。",
        "workiq-evidence-empty": "指定期間に、共有可能なWork IQのTeams発言を確認できませんでした。",
        "workiq-history-unavailable": "Work IQでTeams履歴を取得できませんでした。",
        "team-evidence-empty": "チームの直属メンバーが発言した、あなたも閲覧できる会話を確認できませんでした。関係を推測せず、図の作成は保留しました。",
        "team-identity-unverified": "上司と直属メンバーを一意に確認できなかったため、チームの図を作れませんでした。",
        "manager-unconfigured": "チームの上司が設定されていないため、チームの図を作れませんでした。",
        "source-audience-changed": "元のチャットの閲覧範囲が変わったため、残りの投稿は行いませんでした。",
        "persona-design-rejected": "画像は生成できましたが、日本語・内容・構図の品質チェックを通りませんでした。不確かな画像は送らずに止めています。",
        "persona-evidence-invalid": "画像に使う引用を元の発言と照合できなかったため、作成を止めました。",
        "persona-photo-mismatch": "本人写真が正しく保たれていることを確認できなかったため、画像は送っていません。",
        "persona-text-overflow": "引用を読みやすく配置できなかったため、文字を切り捨てずに作成を止めました。",
        "persona-model-unavailable": "内容の整理か完成画像の確認で、AIサービスとの通信に失敗しました。画像はまだ送っていません。",
        "image-too-large": "画質を落とさずにTeamsへ送信できる画像サイズを超えました。",
        "teams-delivery-error": "Teamsに画像を送信できませんでした。重複を避けるため自動再送はしません。",
        "TimeoutError": "Work IQ調査またはTeamsへの投稿が時間内に完了しませんでした。自動再送はしません。",
    }.get(code, "本人の認証・共有範囲、または必要なデータを確認できなかったため、可視化できませんでした。")


async def create_visualizations(
    *, activity: Any, text: str, modes: tuple[Mode, ...], graph_token: GraphToken,
    agent: str, tenant: str, domains: set[str], zone: str,
    send: Callable[[bytes, str, str], Awaitable[None]],
    send_document: Callable[[bytes, str, str], Awaitable[None]],
    generate_persona: PersonaGenerator, stage: Stage = _ignore_stage,
) -> None:
    if "team-graph" in modes and len(modes) > 1:
        for mode in modes:
            await create_visualizations(
                activity=activity, text=text, modes=(mode,), graph_token=graph_token,
                agent=agent, tenant=tenant, domains=domains, zone=zone, send=send, send_document=send_document,
                generate_persona=generate_persona, stage=stage,
            )
        return
    agent, tenant = agent.casefold(), tenant.casefold()
    chat, requester, end = _request(activity, agent, tenant)
    if not domains:
        raise VisualizationError("internal-domains-unconfigured")
    requested = re.search(r"直近\s*([+-]?\d+)\s*日|\blast\s+([+-]?\d+)\s+days?\b", text, re.I)
    value = next(n for n in requested.groups() if n) if requested else "30"
    days = int(value) if len(value) <= 3 else 0
    if not 1 <= days <= 90:
        raise VisualizationError("invalid-period")
    stage("調査に先立って、私自身の業務アカウントと、このチャットの閲覧範囲を確認しています。")
    async with private_transport(), asyncio.timeout(600):
        graph = await graph_token(GRAPH_SCOPE)
        token = await graph_token(WORK_IQ_SCOPE)
        if not graph or not token:
            raise VisualizationError("delegated-token-unavailable")
        team_members = None
        if "team-graph" in modes:
            from .team_access import manager_team_members
            from .work_iq_tools import WorkIQFailure

            stage("上司と直属メンバーを私自身の権限で確認しています。")
            try:
                team_members = await manager_team_members(agent_id=agent, token_provider=graph_token)
            except WorkIQFailure as error:
                raise VisualizationError(error.code) from error
        async with httpx.AsyncClient(base_url=GRAPH, timeout=15, follow_redirects=False) as client:
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(25),
                follow_redirects=False,
            ) as transport:
                try:
                    async with streamable_http_client(
                        WORK_IQ_ENDPOINT, http_client=transport, terminate_on_close=False,
                    ) as streams:
                        async with ClientSession(*streams) as session:
                            await session.initialize()

                            async def fetch(path: str) -> dict:
                                return await work_iq_fetch(session, path)

                            found = await collect(
                                fetch, client, graph, chat, tenant, agent, requester, domains,
                                end - timedelta(days=days), end, stage=stage, team_members=team_members,
                            )
                            await _deliver_visualizations(
                                found, modes, fetch=fetch, client=client, graph=graph, tenant=tenant,
                                agent=agent, requester=requester, domains=domains, send=send,
                                send_document=send_document, generate_persona=generate_persona, stage=stage,
                            )
                except ExceptionGroup as errors:
                    expected, other = errors.split((VisualizationError, AgentChatError, httpx.HTTPError,
                                                    httpx2.HTTPError, AzureError, MCPError, TimeoutError, ValueError))
                    if other is not None:
                        raise other
                    assert expected is not None
                    cause = expected.exceptions[0]
                    while isinstance(cause, BaseExceptionGroup):
                        cause = cause.exceptions[0]
                    raise VisualizationError(failure_code(cause)) from None


async def _deliver_visualizations(
    found: Collection, modes: tuple[Mode, ...], *, fetch: Fetch, client: httpx.AsyncClient,
    graph: str, tenant: str, agent: str, requester: str, domains: set[str],
    send: Callable[[bytes, str, str], Awaitable[None]],
    send_document: Callable[[bytes, str, str], Awaitable[None]],
    generate_persona: PersonaGenerator, stage: Stage,
) -> None:
    from .persona_context import collect_context, recheck_context
    from .work_knowledge_html import render_knowledge_html

    for mode in modes:
        snapshot = found.snapshot
        context_records = []
        if mode == "persona":
            snapshot = replace(snapshot, people=dict(snapshot.people), observations=list(snapshot.observations),
                               incomplete=Counter(snapshot.incomplete))
            if not snapshot.people[agent].photo:
                raise VisualizationError(
                    {"写真未登録": "agent-photo-missing", "写真アクセス不可": "agent-photo-denied"}.get(
                        snapshot.people[agent].photo_status, "agent-photo-invalid"
                    )
                )
            stage("あなたも受信・参加したメールと予定へ調査を広げ、会話と照合しています。")
            context_records = await collect_context(
                fetch, snapshot, requester=requester, graph=client,
                headers={"Authorization": f"Bearer {graph}"}, domains=domains,
            )
            artwork = await generate_persona(snapshot)
            result = artwork.data
            selected = []
            # Only quote origins used in the poster; avoid leaking agent-mailbox-only URLs.
            for i, item in artwork.references:
                origin = f"根拠 {i}（{item.date:%m/%d}・{snapshot.people[item.author].name}・{item.source.kind}）"
                selected.append(f"[{origin}]({item.link})" if item.link else origin)
            citations = " / ".join(selected)
            caption = (
                f"私が見ている仕事の世界を、一枚にまとめました 🎨\n\n"
                f"調査対象：Teams {snapshot.reviewed_sources}チャットと、あなたと共有している"
                f"メール・予定 {len(context_records)}件。引用から図解全体を生成し、写真には実際のプロフィール画像を使っています。"
                f"依頼・予定と実績は区別し、確認できない役割や価値観は補っていません。"
                "\n調査上の制約：" + (
                    "、".join(f"{key.replace('mail:', 'メール：').replace('calendar:', '予定：')} {count}件"
                             for key, count in snapshot.incomplete.items()) or "追加の制約なし"
                ) +
                f"\n\n{citations}"
            )
        else:
            stage("人物と話題を選んで根拠を確認できるナレッジグラフを作っています。")
            result = await asyncio.to_thread(render_knowledge_html, snapshot, team=mode == "team-graph")
        stage("成果物を返す前に、根拠の閲覧範囲と変更の有無をもう一度確認しています。")
        for source in dict.fromkeys([found.destination, *found.sources]):
            verified = await authorized_source(
                client, graph, source.chat, tenant, agent, requester, destination=source == found.destination,
            )
            if verified != source:
                raise VisualizationError("source-audience-changed")
        await recheck_context(fetch, context_records)
        title = {"persona": "仕事のインフォグラフィック", "graph": "仕事のナレッジグラフ",
                 "team-graph": "チームのナレッジグラフ"}[mode]
        if mode == "persona":
            stage("閲覧範囲を確認できたので、このチャットに画像を送っています。")
            await send(result, f"{title}.jpg", f"**{title}**\n\n{caption}")
        else:
            stage("閲覧範囲を確認できたので、依頼者限定でHTMLを共有しています。")
            graph_caption = (
                f"Work IQ：Teams {snapshot.reviewed_sources}件のチャット、"
                f"対象期間の{len(snapshot.observations)}発言。人物や話題を選ぶと根拠を確認できます。"
                "線は語句の一致であり、関係の意味は未検証です。"
            )
            await send_document(result, f"{title}.html", f"**{title}**\n\n{graph_caption}")
        logger.info(
            "Work visualization submitted: mode=%s sources=%d observations=%d people=%d photos=%d gaps=%d",
            mode, snapshot.reviewed_sources, len(snapshot.observations), len(snapshot.people),
            sum(person.photo is not None for person in snapshot.people.values()), sum(snapshot.incomplete.values()),
        )
