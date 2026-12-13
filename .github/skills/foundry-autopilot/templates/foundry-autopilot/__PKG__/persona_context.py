"""Extend a work sketch with audience-verified mail and calendar evidence."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx2
from mcp.shared.exceptions import MCPError

from .work_identity_visualization import (
    Fetch, Observation, Snapshot, Source, VisualizationError, _body_text, _instant,
    _label, _obj, _person, _PRACTICES, _TOPICS, failure_code, fetch_pages, requested_modes,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ContextRecord:
    path: str
    kind: str
    digest: str


def _digest(record: dict) -> str:
    content = {key: value for key, value in record.items() if not key.startswith("@odata.")}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _address(recipient: dict) -> str:
    return str(_obj(recipient.get("emailAddress")).get("address") or "").casefold()


def _event_time(value: dict) -> datetime | None:
    date = str(value.get("dateTime") or "")
    instant = _instant(date)
    if instant:
        return instant
    zone = str(value.get("timeZone") or "")
    if zone == "Tokyo Standard Time":
        zone = "Asia/Tokyo"
    try:
        return datetime.fromisoformat(date).replace(tzinfo=ZoneInfo(zone))
    except (ValueError, ZoneInfoNotFoundError):
        return None


def shared_record(record: dict, kind: str, agent_upn: str, requester_upn: str) -> bool:
    if record.get("sensitivity") not in (None, "normal"):
        return False
    if kind == "mail":
        visible = {_address(_obj(record.get("from")))}
        visible.update(_address(_obj(person)) for key in ("toRecipients", "ccRecipients")
                       for person in (record.get(key) or []))
        return {agent_upn, requester_upn} <= visible
    visible = {_address(_obj(record.get("organizer")))}
    visible.update(_address(_obj(person)) for person in (record.get("attendees") or []))
    return not record.get("isCancelled") and {agent_upn, requester_upn} <= visible


def _content(record: dict) -> str:
    return _label(str(record.get("subject") or "") + " — " + _body_text(_obj(record.get("body"))), 800)


async def collect_context(
    fetch: Fetch, snapshot: Snapshot, *, requester: str, graph, headers: dict, domains: set[str],
) -> list[ContextRecord]:
    own = snapshot.people[snapshot.agent]
    caller = snapshot.people.get(requester)
    if caller is None:
        caller = await _person(fetch, graph, headers, requester, domains, own=False)
        snapshot.people[requester] = caller
    if not own.upn or not caller.upn:
        raise VisualizationError("directory-identity-unverified")
    agent_upn, requester_upn = own.upn.casefold(), caller.upn.casefold()
    specifications = [
        ("mail", "/me/messages", {
            "$select": "id,subject,body,from,toRecipients,ccRecipients,receivedDateTime,sensitivity",
            "$filter": f"receivedDateTime ge {snapshot.start.isoformat()} and receivedDateTime lt {snapshot.end.isoformat()}",
            "$orderby": "receivedDateTime desc", "$top": "10",
        }),
        ("calendar", "/me/calendarView", {
            "startDateTime": snapshot.start.isoformat(), "endDateTime": snapshot.end.isoformat(),
            "$select": "id,subject,body,organizer,attendees,start,sensitivity,isCancelled", "$top": "10",
        }),
    ]
    records: list[ContextRecord] = []
    seen: set[tuple[str, str]] = set()
    for kind, resource, query in specifications:
        try:
            rows, gap = await fetch_pages(fetch, resource + "?" + urlencode(query), resource, 10)
            if gap:
                snapshot.incomplete[f"{kind}: {gap}"] += 1
        except (VisualizationError, MCPError, httpx2.HTTPError) as error:
            logger.warning("Work context unavailable: kind=%s code=%s", kind, failure_code(error))
            snapshot.incomplete[f"{kind}: 取得不可"] += 1
            continue
        for record in rows:
            if sum(item.kind == kind for item in records) >= 12:
                snapshot.incomplete[f"{kind}: 調査件数の上限"] += 1
                break
            identifier = record.get("id")
            if not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9_+=-]{1,2048}", identifier):
                snapshot.incomplete[f"{kind}: 識別子不明"] += 1
                continue
            if (kind, identifier) in seen:
                continue
            seen.add((kind, identifier))
            if not shared_record(record, kind, agent_upn, requester_upn):
                snapshot.incomplete[f"{kind}: 共有範囲外"] += 1
                continue
            date = (_instant(record.get("receivedDateTime")) if kind == "mail"
                    else _event_time(_obj(record.get("start"))))
            text = _content(record)
            if date is None or not snapshot.start <= date < snapshot.end:
                snapshot.incomplete[f"{kind}: 期間・時刻未確認"] += 1
                continue
            if not text or requested_modes(text):
                continue
            author = snapshot.agent if _address(_obj(record.get("from" if kind == "mail" else "organizer"))) == agent_upn else requester
            source = Source(f"{kind}:{identifier}", None, frozenset({snapshot.agent, requester}), kind)
            topics = tuple(name for name, pattern in _TOPICS.items() if re.search(pattern, text, re.I))
            practices = tuple(name for name, pattern in _PRACTICES.items() if re.search(pattern, text, re.I))
            snapshot.observations.append(Observation(source, identifier, author, date, topics, practices, text))
            path = f"/me/{'messages' if kind == 'mail' else 'events'}/{quote(identifier, safe='')}"
            path += "?" + urlencode({"$select": query["$select"]})
            records.append(ContextRecord(path, kind, _digest(record)))
    snapshot.observations.sort(key=lambda item: item.date, reverse=True)
    return records


async def recheck_context(fetch: Fetch, records: list[ContextRecord]) -> None:
    for source in records:
        current = await fetch(source.path)
        if _digest(current) != source.digest:
            raise VisualizationError("source-audience-changed")
