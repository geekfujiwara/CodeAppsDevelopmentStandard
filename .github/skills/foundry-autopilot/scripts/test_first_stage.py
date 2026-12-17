#!/usr/bin/env python3
"""Real Teams Graph conversations plus correlated evaluation-Hub evidence.

Never substitute a headless test for a Teams conversation. Exit 2 means unmeasured,
not passed. --execute sends test messages only to the selected hired teammate.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import html
import importlib
import io
import json
import os
import re
import sys
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlparse
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from requests import RequestException, Session

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
ARM = "https://management.azure.com"
LOGS = "https://api.loganalytics.io"
CALENDAR_CASE = "agent-calendar-availability"
REQUIRED_CASES = {"welcome", "conversation", "profile-photo-reply", "markdown-bold",
                  "workiq-calendar", "news-web", "skills-document",
                  CALENDAR_CASE, "workiq-people", "presentation-history", "presentation-brief",
                  "code-execution", "skill-recommendation",
                  "custom-skill-create", "custom-skill-use",
                  "feedback-intake", "feedback-intake-proposal", "feedback-intake-confirmation",
                  "schedule", "image", "internal-mail", "mail-retrieve", "owner-chat",
                  "routine", "dataverse"}
OPTIONAL_CASES: set[str] = set()


class ArtifactAccessDenied(ValueError):
    """The completed Teams reply was delivered, but the recipient cannot read its artifact."""


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def plain(value: str) -> str:
    lines = []
    for line in value.splitlines():
        row = line.strip()
        if row.startswith("|") and row.endswith("|"):
            cells = [cell.strip() for cell in row[1:-1].split("|")]
            if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                lines.append(" ".join(cells))
        else:
            lines.append(line)
    value = "\n".join(lines)
    value = re.sub(r"(?m)^[ \t]*(?:\d+[.)]|[-+])\s+", "", value)
    blocks = r"</?(?:br|p|div|li|ul|ol|table|tr|th|td|h[1-6])\b[^>]*>"
    text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(blocks, " ", value, flags=re.I)))
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return " ".join(re.sub(r"[*_`#]", "", text).split())


def escaped(value: str) -> str:
    return value.replace("'", "''")


def onedrive_links(message: dict) -> list[tuple[str, str]]:
    body = message.get("body") or {}
    content = body.get("content") or ""
    if body.get("contentType") == "html":
        links = [(plain(label), html.unescape(url)) for url, label in re.findall(
            r"""<a\b[^>]*\shref\s*=\s*['"]([^'"]+)['"][^>]*>(.*?)</a>""", content, re.I | re.S
        )]
    else:
        links = re.findall(r"\[([^\]]+)\]\(\s*<?(https://[^>\s)]+)>?\s*\)", content)
    result = []
    for label, url in links:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if (parsed.scheme == "https" and not parsed.username
                and (host.endswith(".sharepoint.com") or host == "1drv.ms")):
            result.append((label, url))
    return result


def assert_case(case: dict, turn: dict, prefix: str, marker: str) -> None:
    response = turn.get(f"{prefix}_response") or ""
    require(bool(response.strip()), "The Hub turn has an empty response.")
    require(marker in (turn.get(f"{prefix}_query") or ""), "Hub log does not match this run.")
    calls = json.loads(turn.get(f"{prefix}_toolcalls") or "[]")
    require(isinstance(calls, list) and all(isinstance(call, dict) for call in calls),
            "Hub tool calls must be a JSON array of records.")
    tool_names = [
        f"{call.get('server') or ''} {call.get('name') or ''}".casefold()
        for call in calls if call.get("success") is True
    ]
    for alternatives in case.get("tools", []):
        if alternatives == "skill" and case.get("skill"):
            continue
        require(any(name.casefold() in tool for name in alternatives.split("|") for tool in tool_names),
                f"{case['id']}: required tool has no verified successful completion: {alternatives}")
    if case["id"] == CALENDAR_CASE:
        successful = [
            call for call in calls
            if call.get("success") is True and call.get("name") == "get_calendar_availability"
        ]
        require(len(successful) == 1, "Expected one successful Work IQ calendar tool call.")
        require(not any(
            call.get("name") not in {"get_calendar_availability", "task_complete", "report_intent", "update_todo"}
            for call in calls),
                "The availability-only turn attempted a tool other than the allowed read.")
    if case["id"] == "conversation":
        require(marker in response, "The final conversation reply does not contain this test's marker.")
        require(bool(re.search(r"[\u2600-\u27bf\U0001f300-\U0001faff]", response)),
                "The introduction did not include the requested emoji.")
    if case["id"] == "workiq-calendar":
        require(len(re.findall(r"\d{1,2}:\d{2}", response)) >= 2, "No two concrete meeting times.")
        require(bool(re.search(r"JST|日本時間|UTC\+0?9|Asia/Tokyo", response)), "No meeting timezone.")
    if case["id"] == "workiq-people":
        successful = [call for call in calls if call.get("success") is True]
        forbidden = ("list_agents", "dataverse", "graph")
        require(not any(
            any(value in f"{call.get('server') or ''} {call.get('name') or ''}".casefold()
                for value in forbidden)
            for call in successful
        ), "Employee search used a non-Work-IQ directory substitute.")
    if case["id"] == "presentation-brief":
        successful_names = [
            str(call.get("name") or "").casefold()
            for call in calls if call.get("success") is True
        ]
        require(
            not any(
                name in {"code_interpreter", "deliver_file"}
                for name in successful_names
            ),
            "A managed PowerPoint must be downloaded and saved by one tool, not passed as a sandbox path.",
        )
    if case["id"] == "code-execution":
        require(marker in response and re.search(r"(?<!\d)25(?!\d)", response),
                "The managed Foundry code execution did not return the expected count.")
    if case.get("links"):
        links = set(re.findall(r"https://[^\s<>\"')\]]+", response))
        require(len(links) >= case.get("minLinks", 1), "Too few distinct news source links.")
    if case["id"] == "skill-recommendation":
        require(all(re.search(term, response) for term in (r"決定|決まった", r"担当", r"期限", r"まとめ|整理")),
                "The suggestion should offer a concrete decisions/owner/deadline follow-up.")
        require(not any(
            call.get("success") is True
            and call.get("name") not in {"skill", "task_complete", "report_intent", "update_todo"}
            for call in calls
        ), "A skill suggestion must not execute a business tool before being asked.")


def assert_html(content: str, marker: str) -> None:
    require(marker in content, "Downloaded document does not belong to this test.")
    require(not re.search(r"<script\b|javascript:", content, re.I), "Active script in the document.")
    for pattern, label in ((r"<html\b", "HTML"), (r"<h[12]\b", "heading"),
                           (r"<table\b", "comparison table"), (r"<style\b|style=", "styling"),
                           (r"<meta[^>]+viewport", "responsive viewport"), (r"<a\b[^>]+href=", "source link")):
        require(bool(re.search(pattern, content, re.I)), f"Document missing {label}.")


def speaker_notes_text(xml: bytes) -> str:
    root = ElementTree.fromstring(xml)
    namespaces = {
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    }
    values: list[str] = []
    for shape in root.findall(".//p:sp", namespaces):
        placeholder = shape.find("./p:nvSpPr/p:nvPr/p:ph", namespaces)
        if placeholder is None:
            continue
        if (placeholder.get("type") or "body") != "body":
            continue
        values.extend(
            node.text or ""
            for node in shape.findall(".//a:t", namespaces)
        )
    return "\n".join(values).strip()


def assert_presentation(
    data: bytes,
    marker: str,
    image_sha256: str = "",
    *,
    expected_slides: int = 3,
    speaker_notes: bool = False,
    required_urls: tuple[str, ...] = (),
) -> dict:
    require(bool(data) and len(data) <= 10_000_000, "PowerPoint artifact is empty or too large.")
    from pptx import Presentation

    try:
        opened = Presentation(io.BytesIO(data))
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise ValueError("The delivered PowerPoint cannot be opened by python-pptx.") from error
    require(
        len(opened.slides) == expected_slides,
        "python-pptx did not open the expected PowerPoint slide count.",
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        slides = [name for name in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        media = [name for name in names if name.startswith("ppt/media/")]
        package_text = html.unescape("\n".join(
            archive.read(name).decode("utf-8", "ignore")
            for name in names
            if name.endswith((".xml", ".rels"))
        ))
        require(
            len(slides) == expected_slides,
            f"The PowerPoint has {len(slides)} slides, expected {expected_slides}.",
        )
        require("ppt/presentation.xml" in names, "The PowerPoint package is incomplete.")
        slide_text = "\n".join(
            archive.read(name).decode("utf-8", "ignore")
            for name in names
            if re.fullmatch(r"ppt/(?:slides/slide|notesSlides/notesSlide)\d+\.xml", name)
        )
        require(marker in slide_text, "The PowerPoint slides and notes do not contain the test marker.")
        if speaker_notes:
            notes = [
                name for name in names
                if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name)
            ]
            require(
                len(notes) == expected_slides,
                "The PowerPoint does not have speaker notes on every slide.",
            )
            for name in notes:
                note_text = speaker_notes_text(archive.read(name)).replace(
                    marker, ""
                )
                require(
                    bool(note_text.strip()),
                    "A PowerPoint speaker-notes slide contains no explanation beyond the marker.",
                )
        if image_sha256:
            require(
                any(
                    hashlib.sha256(archive.read(name)).hexdigest() == image_sha256
                    for name in media
                ),
                "The prior Teams image was not embedded byte-for-byte in the PowerPoint.",
            )
        missing_urls = [
            url for url in required_urls if url not in package_text
        ]
        require(
            not missing_urls,
            "The PowerPoint did not preserve the source links from the preceding conversation.",
        )
    return {
        "slides": len(slides),
        "speakerNotes": speaker_notes,
        "embeddedConversationImage": bool(image_sha256),
        "preservedConversationUrls": len(required_urls),
    }


def image_details(data: bytes) -> dict | None:
    from PIL import Image

    if not data or len(data) > 20_000_000:
        return None
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            details = {"format": image.format, "width": image.width, "height": image.height}
            image.verify()
            return details
    except (OSError, ValueError):
        return None


def graph_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def graph_utc(value: datetime) -> dict[str, str]:
    return {"dateTime": value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(), "timeZone": "UTC"}


def calendar_slots(start: datetime, availability: str) -> list[tuple[str, str, str]]:
    free = availability.find("0")
    busy = next((index for index, status in enumerate(availability) if status != "0"), -1)
    require(free >= 0 and busy >= 0, "The calendar fixture must contain free and occupied 30-minute slots.")
    result = []
    for index, status in ((free, "空き"), (busy, "予定あり")):
        slot_start = start + timedelta(minutes=30 * index)
        slot_end = slot_start + timedelta(minutes=30)
        result.append((slot_start.strftime("%H:%M"), slot_end.strftime("%H:%M"), status))
    return result


def assert_calendar_reply(marker: str, expected: list[tuple[str, str, str]], reply: dict) -> None:
    actual = plain((reply.get("body") or {}).get("content") or "")
    require(marker in actual, "The Teams calendar reply does not identify the exact acceptance turn.")
    require(not re.search(r"件名|場所|本文|subject|location", actual, re.I),
            "The availability reply exposed calendar event details.")
    for start, end, label in expected:
        pattern = (
            rf"(?<!\d){re.escape(start)}\s*[〜～~\-–—]\s*"
            rf"{re.escape(end)}\s*(?:[（(][^）)]{{1,24}}[）)])?\s*"
            rf"[：:]\s*{label}"
        )
        require(re.search(pattern, actual) is not None,
                f"Teams did not report the independently verified {start}-{end} {label} slot.")


class Acceptance:
    def __init__(self, env: dict[str, str], auth, timeout: int = 900, poll: int = 5):
        self.env, self.auth, self.timeout, self.poll = env, auth, timeout, poll
        self.directory = auth.get_session(GRAPH_SCOPE)
        self.graph = self.directory
        self._session_auth: dict[int, tuple[str, str | None]] = {
            id(self.directory): (GRAPH_SCOPE, None),
        }
        if client_id := env.get("TEAMS_E2E_GRAPH_CLIENT_ID", "").strip():
            from azure.core.exceptions import ClientAuthenticationError

            try:
                token = auth.get_token(GRAPH_SCOPE, client_id=client_id)
            except ClientAuthenticationError as exc:
                raise RuntimeError(
                    "The delegated Teams test client needs consent and the owner's shared browser sign-in."
                ) from exc
            self.graph = Session()
            self.graph.headers["Authorization"] = f"Bearer {token}"
            self._session_auth[id(self.graph)] = (GRAPH_SCOPE, client_id)
        self.dv = auth.get_session(env["DATAVERSE_URL"].rstrip("/") + "/.default")
        self.arm = auth.get_session(f"{ARM}/.default")
        self._session_auth[id(self.dv)] = (env["DATAVERSE_URL"].rstrip("/") + "/.default", None)
        self._session_auth[id(self.arm)] = (f"{ARM}/.default", None)
        self.prefix = env["PUBLISHER_PREFIX"]
        self.agent = env["AGENTIC_USER_ID"]
        self.key = env["EVAL_AGENT_KEY"]
        self.chat = ""
        self.run_id = "accept-" + uuid.uuid4().hex
        self.last_sent: dict | None = None
        self.started_at = datetime.now(timezone.utc)
        self.completed_markers: set[str] = set()
        self.teammate_name = ""
        self.mail_canary = uuid.uuid4().hex
        self.runtime_version = ""
        self.use_work_iq = env.get("WORK_IQ_ACCEPTANCE", "false").strip().lower() == "true"
        self._work_iq = None
        self.last_image_sha256 = ""
        self.people_expected_name = ""
        self.expected_profile_photo_sha256 = ""
        self.case_contexts: dict[str, dict[str, Any]] = {}
        suffix = uuid.uuid4().hex[:10]
        self.custom_skill_name = f"conversation-summary-{suffix}"
        self.custom_skill_trigger = f"定型まとめ {suffix}"
        self.custom_skill_canary = f"skill-ready-{suffix}"

    def request(self, session, method: str, url: str, **kwargs):
        refreshed = False
        for attempt in range(3):
            response = session.request(method, url, timeout=60, **kwargs)
            if (
                response.status_code == 401
                and not refreshed
                and id(session) in self._session_auth
            ):
                scope, client_id = self._session_auth[id(session)]
                token = self.auth.get_token(scope, client_id=client_id)
                session.headers["Authorization"] = f"Bearer {token}"
                refreshed = True
                continue
            if (
                method.upper() == "GET"
                and response.status_code in {429, 502, 503, 504}
                and attempt < 2
            ):
                retry_after = response.headers.get("Retry-After", "2")
                try:
                    delay = min(max(int(retry_after), 1), 10)
                except ValueError:
                    delay = 2
                time.sleep(delay)
                continue
            break
        response.raise_for_status()
        return response.json() if response.content and response.headers.get("Content-Type", "").startswith("application/json") else {}

    def collection(self, session, url: str, **kwargs) -> list[dict]:
        origin = urlparse(url).netloc
        rows = []
        while url:
            require(urlparse(url).scheme == "https" and urlparse(url).netloc == origin,
                    "Refusing a cross-origin continuation URL.")
            body = self.request(session, "GET", url, **kwargs)
            rows.extend(body.get("value", []))
            url = body.get("@odata.nextLink", "")
            kwargs = {}
        return rows

    def hub(self, table: str, expression: str) -> list[dict]:
        return self.collection(
            self.dv, f"{self.env['DATAVERSE_URL'].rstrip('/')}/api/data/v9.2/{self.prefix}_{table}",
            params={"$filter": expression, "$top": 100},
        )

    def connect(self, *, require_skills: bool = True, existing_only: bool = False) -> None:
        me = self.request(self.graph, "GET", f"{GRAPH}/me")
        require(me["id"] == self.env["AGENT_OWNER_ID"], "The signed-in test account is not the selected owner.")
        agent = self.request(self.directory, "GET", f"https://graph.microsoft.com/beta/users/{self.agent}")
        require(bool(agent.get("identityParentId")), "Not a hired agent user.")
        require(agent["identityParentId"] == self.env["AGENT_INSTANCE_APP_ID"], "Hired identity does not match configuration.")
        expected_display = self.env.get("AGENT_DISPLAY_NAME", "").strip()
        require(
            not expected_display
            or str(agent.get("displayName") or "").strip() == expected_display,
            "The hired agent user's display name does not match the configured teammate name.",
        )
        p = self.prefix
        rows = self.hub("evalagents", f"{p}_agentkey eq '{escaped(self.key)}'")
        require(len(rows) == 1, "Hub must contain exactly one master row for this teammate.")
        self.teammate_name = rows[0].get(f"{p}_name") or ""
        if require_skills:
            require(bool(self.hub("skills", f"{p}_agentkey eq '{escaped(self.key)}'")), "Skills have not synced to the Hub.")
        participants = {me["id"], self.agent}
        chats = self.collection(self.graph, f"{GRAPH}/me/chats", params={
            "$filter": "chatType eq 'oneOnOne'", "$expand": "members", "$top": 25,
        })
        existing = [chat for chat in chats if chat.get("chatType") == "oneOnOne"
                    and {member.get("userId") for member in chat.get("members", [])} == participants]
        require(len(existing) <= 1, "The selected developer and teammate have ambiguous 1:1 chats.")
        if existing:
            self.chat = existing[0]["id"]
            return
        require(not existing_only, "No existing owner/agent one-on-one chat was found. No chat was created.")
        members = [{"@odata.type": "#microsoft.graph.aadUserConversationMember", "roles": ["owner"],
                    "user@odata.bind": f"{GRAPH}/users('{identifier}')"} for identifier in (me["id"], self.agent)]
        self.chat = self.request(self.graph, "POST", f"{GRAPH}/chats",
                                 json={"chatType": "oneOnOne", "members": members})["id"]

    def wait_turn(self, marker: str, source: str = "chat") -> dict:
        p = self.prefix
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            turns = self.hub("evalturns", f"{p}_agentkey eq '{escaped(self.key)}' and "
                            f"{p}_source eq '{source}' and contains({p}_query,'{escaped(marker)}')")
            if turns:
                require(len(turns) == 1, "Multiple matching Hub turns; correlation is ambiguous.")
                return turns[0]
            time.sleep(self.poll)
        raise TimeoutError(f"No {source} Hub log for {marker} within {self.timeout}s.")

    def wait_reply(self, turn: dict, sent_at: str) -> dict:
        deadline = time.monotonic() + self.timeout
        expected = plain(turn[f"{self.prefix}_response"])
        require(bool(expected), "No final answer in Hub log.")
        while time.monotonic() < deadline:
            messages = self.collection(self.graph, f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages",
                                       params={"$top": 50})
            for message in messages:
                sender = (message.get("from") or {}).get("user") or {}
                body = (message.get("body") or {}).get("content") or ""
                # A typing/progress acknowledgement cannot satisfy the final-answer check.
                if (sender.get("id") == self.agent and message.get("createdDateTime")
                        and graph_time(message["createdDateTime"]) >= graph_time(sent_at)
                        and expected in plain(body)):
                    return message
            time.sleep(self.poll)
        raise TimeoutError("Hub has a result, but no matching final reply arrived from the agent user in Teams.")

    def wait_agent_message(self, sent_at: str, expected: str, *, exclude_id: str = "") -> dict:
        deadline = time.monotonic() + self.timeout
        url = f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages"
        while time.monotonic() < deadline:
            matches = []
            for message in self.collection(self.graph, url, params={"$top": 30}):
                sender = (message.get("from") or {}).get("user") or {}
                body = (message.get("body") or {}).get("content") or ""
                if (sender.get("id") == self.agent and message["id"] != exclude_id
                        and message.get("createdDateTime")
                        and graph_time(message["createdDateTime"]) >= graph_time(sent_at)
                        and plain(body) == plain(expected)):
                    matches.append(message)
            if matches:
                require(len(matches) == 1, "Duplicate teammate test messages arrived in Teams.")
                return matches[0]
            time.sleep(self.poll)
        raise TimeoutError("The exact teammate message did not arrive in the owner's Teams chat.")

    def wait_skill(self, key: str) -> dict:
        p = self.prefix
        full_key = escaped(f"{self.key}:{key}")
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            rows = self.hub("skills", f"{p}_skillkey eq '{full_key}'")
            if rows:
                require(len(rows) == 1 and rows[0].get(f"{p}_agentkey") == self.key
                        and bool(rows[0].get(f"{p}_body")), "The new Hub skill is ambiguous or incomplete.")
                return rows[0]
            time.sleep(self.poll)
        raise TimeoutError(f"The {key} skill did not sync to the evaluation Hub.")

    def work_iq(self, ai):
        if self._work_iq is None:
            from configure_work_iq import WorkIQ, work_iq_resource

            user = self.request(self.directory, "GET", f"{GRAPH}/me", params={"$select": "id"})
            require(user["id"] == self.env["AGENT_OWNER_ID"],
                    "The delegated Work IQ verification must run as the test recipient.")
            work_iq_resource(self.directory)
            pilot = WorkIQ(self.env)
            with self.auth.get_session(f"{ARM}/.default") as arm:
                pilot.check_connection(arm)
                catalog = pilot.runtime_catalog(
                    arm, ai, apply=False, expected_hash=None, disable_approval=True,
                )
            if catalog is None:
                raise RuntimeError("The pinned Work IQ runtime catalog is unavailable.")
            version, tools = catalog
            expected_version = self.env.get("WORK_IQ_RUNTIME_TOOLBOX_VERSION", "").strip()
            require(version == expected_version, "The Work IQ runtime catalog does not match its configured version pin.")
            require({"fetch", "fetch_blob"} <= set(tools),
                    "The Work IQ runtime catalog does not expose the required read-only artifact tools.")
            self._work_iq = (pilot, version)
        return self._work_iq

    def work_iq_document(
        self, token: str, marker: str, scope: str, *, filename: str | None = None,
        max_bytes: int = 5_000_000, allow_filename_mismatch: bool = False,
    ) -> bytes:
        from configure_work_iq import FOUNDRY_SCOPE

        with self.auth.get_session(FOUNDRY_SCOPE) as ai:
            pilot, version = self.work_iq(ai)
            base = f"/shares/{token}"
            item, share = pilot.fetch(
                ai, [f"{base}/driveItem", f"{base}?$expand=permission"],
                runtime_version=version,
            )
            expected_name = filename or f"{marker}.html"
            actual_name = str(item.get("name") or "")
            filename_matches = actual_name == expected_name or (
                allow_filename_mismatch and actual_name.casefold().endswith(".html")
            )
            require(bool(item.get("file")) and filename_matches,
                    "Work IQ metadata did not match the requested artifact "
                    f"(file={bool(item.get('file'))}, name_match={actual_name == expected_name}, "
                    f"size_present={bool(item.get('size'))}); contents were not logged.")
            permission = share.get("permission") or {}
            link = permission.get("link") or {}
            require((item.get("shared") or {}).get("scope") == scope and link.get("scope") == scope
                    and link.get("type") == "view" and permission.get("roles") == ["read"],
                    "The recipient could not verify the exact view-only, non-anonymous sharing scope.")
            blob = pilot.call(
                ai, "fetch_blob", {"path": f"{base}/driveItem/content"},
                runtime_version=version,
            )
        encoded = blob.get("base64Content")
        require(blob.get("statusCode") == 200 and isinstance(encoded, str) and len(encoded) <= 6_666_668,
                "Work IQ did not return bounded file bytes for the same sharing link.")
        data = base64.b64decode(encoded, validate=True)
        require(0 < len(data) == item.get("size") == blob.get("sizeBytes") <= max_bytes,
                "OneDrive metadata and the downloaded file disagree on size.")
        return data

    def document(self, marker: str, sent_at: str, reply: dict) -> dict:
        message_url = f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages"
        start, end = graph_time(sent_at), graph_time(reply["createdDateTime"])
        marked = {}
        for message in self.collection(self.graph, message_url, params={"$top": 50}):
            sender = (message.get("from") or {}).get("user") or {}
            created = message.get("createdDateTime")
            if sender.get("id") != self.agent or not created or not start <= graph_time(created) <= end:
                continue
            for label, link in onedrive_links(message):
                if label == f"{marker}.html":
                    marked.setdefault(link, message["id"])
        links = marked or {link: reply["id"] for _, link in onedrive_links(reply)}
        require(len(links) == 1, "The agent did not deliver one unambiguous OneDrive link in Teams.")
        link, message_id = next(iter(links.items()))
        token = "u!" + base64.urlsafe_b64encode(link.encode()).decode().rstrip("=")
        expected_scope = "organization"
        if self.use_work_iq:
            data = self.work_iq_document(token, marker, expected_scope)
            assert_html(data.decode("utf-8-sig"), marker)
            return {"messageId": message_id, "bytes": len(data), "scope": expected_scope, "via": "foundry-work-iq"}
        response = self.graph.get(f"{GRAPH}/shares/{token}/driveItem",
                                  headers={"Prefer": "redeemSharingLinkIfNecessary"}, timeout=60)
        if response.status_code == 403:
            raise ArtifactAccessDenied("The owner could not open the OneDrive link (Graph HTTP 403).")
        require(response.ok, f"Could not open the OneDrive link (Graph HTTP {response.status_code}).")
        item = response.json()
        require(bool(item.get("file")) and item.get("name") == f"{marker}.html",
                "The link is not the exact HTML file requested in this turn.")
        drive = quote(item["parentReference"]["driveId"], safe="")
        item_id = quote(item["id"], safe="")
        permissions = self.collection(self.graph, f"{GRAPH}/drives/{drive}/items/{item_id}/permissions")
        scopes = {permission["link"].get("scope") for permission in permissions if permission.get("link")}
        require(expected_scope in scopes and "anonymous" not in scopes,
                "The delivered file does not have the expected non-anonymous sharing scope.")
        response = self.graph.get(f"{GRAPH}/drives/{drive}/items/{item_id}/content", timeout=60)
        response.raise_for_status()
        require(len(response.content) <= 5_000_000, "HTML artifact exceeds acceptance-test size limit.")
        assert_html(response.content.decode("utf-8-sig"), marker)
        return {"messageId": message_id, "bytes": len(response.content), "scope": expected_scope}

    def presentation(
        self,
        marker: str,
        sent_at: str,
        reply: dict,
        *,
        expected_slides: int = 3,
        speaker_notes: bool = False,
        use_conversation_image: bool = False,
        required_urls: tuple[str, ...] = (),
    ) -> dict:
        if use_conversation_image:
            require(
                bool(self.last_image_sha256),
                "No preceding conversation image was measured for reuse.",
            )
        message_url = f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages"
        start, end = graph_time(sent_at), graph_time(reply["createdDateTime"])
        marked: dict[str, str] = {}
        filename = f"{marker}.pptx"
        for message in self.collection(self.graph, message_url, params={"$top": 50}):
            sender = (message.get("from") or {}).get("user") or {}
            created = message.get("createdDateTime")
            if sender.get("id") != self.agent or not created or not start <= graph_time(created) <= end:
                continue
            for label, link in onedrive_links(message):
                if label == filename:
                    marked.setdefault(link, message["id"])
        links = marked or {link: reply["id"] for _, link in onedrive_links(reply)
                           if plain(_).endswith(filename)}
        require(len(links) == 1, "The agent did not deliver one exact PowerPoint link in Teams.")
        link, message_id = next(iter(links.items()))
        token = "u!" + base64.urlsafe_b64encode(link.encode()).decode().rstrip("=")
        expected_scope = "organization"
        if self.use_work_iq:
            data = self.work_iq_document(
                token, marker, expected_scope, filename=filename, max_bytes=10_000_000
            )
        else:
            response = self.graph.get(
                f"{GRAPH}/shares/{token}/driveItem",
                headers={"Prefer": "redeemSharingLinkIfNecessary"}, timeout=60,
            )
            if response.status_code == 403:
                raise ArtifactAccessDenied("The owner could not open the PowerPoint sharing link.")
            response.raise_for_status()
            item = response.json()
            require(item.get("name") == filename, "The PowerPoint link points to another file.")
            download = self.graph.get(f"{GRAPH}/drives/{item['parentReference']['driveId']}/"
                                      f"items/{item['id']}/content", timeout=60)
            download.raise_for_status()
            data = download.content
        presentation_details = assert_presentation(
            data,
            marker,
            self.last_image_sha256 if use_conversation_image else "",
            expected_slides=expected_slides,
            speaker_notes=speaker_notes,
            required_urls=required_urls,
        )
        return {
            "messageId": message_id, "bytes": len(data), "scope": expected_scope,
            **presentation_details,
        }

    def image(self, sent_at: str, reply: dict) -> dict:
        message_url = f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages"
        start, end = graph_time(sent_at), graph_time(reply["createdDateTime"])
        for message in self.collection(self.graph, message_url, params={"$top": 50}):
            sender = (message.get("from") or {}).get("user") or {}
            created = message.get("createdDateTime")
            if sender.get("id") != self.agent or not created or not start <= graph_time(created) <= end:
                continue
            if details := self.image_in_message(message):
                return details
        raise ValueError("No decodable Teams image was delivered by the agent during this turn.")

    def image_in_message(self, message: dict) -> dict | None:
        def decoded(data: bytes) -> dict | None:
            if details := image_details(data):
                self.last_image_sha256 = hashlib.sha256(data).hexdigest()
                self.last_image_bytes = data
                return {**details, "sha256": self.last_image_sha256, "messageId": message["id"]}
            return None

        body = (message.get("body") or {}).get("content") or ""
        urls = re.findall(r'<img\b[^>]*\bsrc=["\']([^"\']+)', body, re.I)
        urls += [item.get("contentUrl") or "" for item in message.get("attachments") or []]
        for url in urls:
            match = re.fullmatch(r"data:image/[^;]+;base64,(.+)", url, re.I)
            if match:
                try:
                    data = base64.b64decode(match[1], validate=True)
                except (ValueError, binascii.Error):
                    continue
                if details := decoded(data):
                    return details
        if urls or re.search(r"<img\b", body, re.I):
            hosted_url = (f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages/"
                          f"{quote(message['id'], safe='')}/hostedContents")
            for item in self.collection(self.graph, hosted_url):
                response = self.graph.get(f"{hosted_url}/{quote(item['id'], safe='')}/$value", timeout=60)
                response.raise_for_status()
                if details := decoded(response.content):
                    return details
        return None

    def profile_photo(self, source: Path) -> dict:
        if not source.is_file():
            raise ValueError(
                "The initial E2E requires assets/profile.png; select a file or "
                "an Entra profile-photo source during scaffold."
            )
        from set_agent_user_photo import photo_evidence, to_jpeg

        response = self.directory.get(
            f"{GRAPH}/users/{self.agent}/photo/$value",
            timeout=60,
        )
        if response.status_code == 404:
            raise ValueError(
                "The hired agent user has no Entra profile photo."
            )
        response.raise_for_status()
        self.expected_profile_photo_sha256 = hashlib.sha256(
            response.content
        ).hexdigest()
        evidence = photo_evidence(to_jpeg(source), response.content)
        require(
            evidence["matches"],
            "The hired agent photo does not match assets/profile.png.",
        )
        return {
            "source": source.relative_to(source.parent.parent).as_posix(),
            "sha256": self.expected_profile_photo_sha256,
            **evidence,
        }

    def received_mail(self, marker: str, sent_at: str) -> dict:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            messages = self.collection(self.graph, f"{GRAPH}/me/messages", params={
                "$filter": f"subject eq '{escaped(marker)}'",
                "$select": "id,from,subject,receivedDateTime,internetMessageId,toRecipients,ccRecipients",
            })
            matching = [
                message for message in messages
                if message.get("subject") == marker
                and ((message.get("from") or {}).get("emailAddress") or {}).get("address", "").casefold()
                    == self.env["AGENT_UPN"].casefold()
                and graph_time(message["receivedDateTime"]) >= graph_time(sent_at)
            ]
            if matching:
                require(len(matching) == 1, "The agent sent duplicate test emails.")
                mail = matching[0]
                recipients = [entry["emailAddress"]["address"].casefold() for entry in mail["toRecipients"]]
                require(recipients == [self.env["AGENT_OWNER_UPN"].casefold()] and not mail.get("ccRecipients"),
                        "A test mail has a recipient other than the verified developer.")
                return mail
            time.sleep(self.poll)
        raise TimeoutError("The test email was not received from the hired agent.")

    def feedback_rows(self, marker: str) -> list[dict]:
        p = self.prefix
        entity_set = f"{p}_aiteammatefeedbacks"
        id_field = f"{p}_aiteammatefeedbackid"
        return self.collection(
            self.dv,
            f"{self.env['DATAVERSE_URL'].rstrip('/')}/api/data/v9.2/{entity_set}",
            params={
                "$filter": f"contains({p}_name,'{escaped(marker)}')",
                "$select": ",".join((
                    id_field, f"{p}_name", f"{p}_summary", f"{p}_requirements",
                    f"{p}_purpose", f"{p}_category", f"{p}_status", f"{p}_requestedbyemail",
                )),
                "$top": 5,
            },
        )

    def feedback(
        self,
        marker: str,
        *,
        expected_purpose: int = 2,
        expected_category: int = 3,
    ) -> dict:
        p = self.prefix
        entity_set = f"{p}_aiteammatefeedbacks"
        id_field = f"{p}_aiteammatefeedbackid"
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            rows = self.feedback_rows(marker)
            if rows:
                require(len(rows) == 1, "The feedback skill created duplicate acceptance rows.")
                row = rows[0]
                require(marker in row.get(f"{p}_name", "")
                        and marker in row.get(f"{p}_summary", "")
                        and row.get(f"{p}_purpose") == expected_purpose
                        and row.get(f"{p}_category") == expected_category
                        and row.get(f"{p}_status") == 1
                        and row.get(f"{p}_requestedbyemail", "").casefold()
                        == self.env["AGENT_OWNER_UPN"].casefold(),
                        "The feedback row does not match the verified requester and approved values.")
                row_id = row[id_field]
                self.request(
                    self.dv, "DELETE",
                    f"{self.env['DATAVERSE_URL'].rstrip('/')}/api/data/v9.2/{entity_set}({row_id})",
                )
                return {"id": row_id, "removed": True}
            time.sleep(self.poll)
        raise TimeoutError("The feedback skill did not create and read back its acceptance row.")

    def custom_skill(self) -> dict[str, Any] | None:
        p = self.prefix
        entity_set = f"{p}_skills"
        id_field = f"{p}_skillid"
        rows = self.collection(
            self.dv,
            f"{self.env['DATAVERSE_URL'].rstrip('/')}/api/data/v9.2/{entity_set}",
            params={
                "$filter": (
                    f"{p}_agentkey eq '{escaped(self.key)}' and "
                    f"{p}_skillkey eq '{escaped(self.key + ':' + self.custom_skill_name)}'"
                ),
                "$select": ",".join(
                    (
                        id_field,
                        f"{p}_name",
                        f"{p}_skillkey",
                        f"{p}_agentkey",
                        f"{p}_summary",
                        f"{p}_body",
                        f"{p}_builtin",
                    )
                ),
                "$top": 2,
            },
        )
        require(len(rows) <= 1, "Duplicate Custom Skill rows were created for one scenario.")
        return rows[0] if rows else None

    def verify_custom_skill_created(self) -> dict[str, Any]:
        p = self.prefix
        row = self.custom_skill()
        require(row is not None, "The conversation-created Custom Skill was not persisted.")
        require(row.get(f"{p}_name") == self.custom_skill_name, "The Custom Skill name changed.")
        require(
            row.get(f"{p}_agentkey") == self.key
            and row.get(f"{p}_skillkey") == f"{self.key}:{self.custom_skill_name}",
            "The Custom Skill is not bound to this teammate.",
        )
        require(
            row.get(f"{p}_builtin") is False,
            "The conversation-created Custom Skill was marked as a built-in Skill.",
        )
        summary = str(row.get(f"{p}_summary") or "")
        body = str(row.get(f"{p}_body") or "")
        require(
            self.custom_skill_trigger in summary
            and self.custom_skill_trigger in body
            and self.custom_skill_canary in body,
            "The saved Custom Skill does not match its approved trigger and instructions.",
        )
        return {"id": row[f"{p}_skillid"], "name": self.custom_skill_name}

    def cleanup_custom_skill(self) -> dict[str, int]:
        p = self.prefix
        row = self.custom_skill()
        if row is None:
            return {"customSkillsRemoved": 0}
        entity_set = f"{p}_skills"
        row_id = str(row.get(f"{p}_skillid") or "")
        require(
            bool(re.fullmatch(r"[0-9a-fA-F-]{36}", row_id)),
            "The Custom Skill row has an invalid identifier.",
        )
        self.request(
            self.dv,
            "DELETE",
            f"{self.env['DATAVERSE_URL'].rstrip('/')}/api/data/v9.2/{entity_set}({row_id})",
        )
        require(
            self.custom_skill() is None,
            "The Custom Skill cleanup did not read back as deleted.",
        )
        return {"customSkillsRemoved": 1}

    def work_iq_mail(self, subject: str, internet_message_id: str) -> str:
        from configure_work_iq import FOUNDRY_SCOPE

        query = urlencode({"$filter": f"subject eq '{escaped(subject)}'",
                           "$select": "subject,from,internetMessageId", "$top": 2})
        with self.auth.get_session(FOUNDRY_SCOPE) as ai:
            pilot, version = self.work_iq(ai)
            results, = pilot.fetch(ai, [f"/me/messages?{query}"])
        rows = results.get("value") or []
        require(len(rows) == 1 and rows[0].get("subject") == subject
                and bool(internet_message_id) and rows[0].get("internetMessageId") == internet_message_id
                and ((rows[0].get("from") or {}).get("emailAddress") or {}).get("address", "").casefold()
                    == self.env["AGENT_UPN"].casefold(),
                "Work IQ did not read the exact received test email independently verified by Graph.")
        return version

    def trace_target(self) -> tuple[str, str]:
        account = (f"{ARM}/subscriptions/{self.env['AZURE_SUBSCRIPTION_ID']}/resourceGroups/"
                   f"{self.env['AZURE_RESOURCE_GROUP']}/providers/Microsoft.CognitiveServices/accounts/"
                   f"{self.env['AZURE_AI_ACCOUNT']}")
        project = f"{account}/projects/{quote(self.env['AZURE_AI_PROJECT'], safe='')}"
        connections = self.request(self.arm, "GET", f"{project}/connections?api-version=2025-09-01")["value"]
        insights = [item["properties"] for item in connections if item["properties"]["category"] == "AppInsights"]
        default = [item for item in insights if item.get("isDefault") is True]
        selected = default or insights
        require(len(selected) == 1, "The project's App Insights connection is missing or ambiguous.")
        resource_id = selected[0]["target"]
        component = self.request(self.arm, "GET", ARM + resource_id + "?api-version=2020-02-02")
        workspace_id = component["properties"]["WorkspaceResourceId"]
        workspace = self.request(self.arm, "GET", ARM + workspace_id + "?api-version=2023-09-01")
        return resource_id, workspace["properties"]["customerId"]

    def work_iq_ask_evidence(self, marker: str) -> dict:
        require(re.fullmatch(r"accept-[a-f0-9]{32}-workiq-ask", marker) is not None, "Invalid Work IQ test marker.")
        require(re.fullmatch(r"[1-9][0-9]*", self.runtime_version) is not None, "Expected runtime version is missing.")
        resource_id, workspace_guid = self.trace_target()
        since = self.started_at.strftime("%Y-%m-%dT%H:%M:%S")
        query = (
            f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
            f"and TimeGenerated >= datetime({since}) "
            f"| where Message startswith {json.dumps('Work IQ Ask evidence: ' + marker + ' ')} "
            f"or Message startswith {json.dumps('Work IQ Ask fixture: ' + marker + ' ')} "
            '| project Message | take 30'
        )
        expected = f"Work IQ Ask evidence: {marker} version={self.runtime_version} outcome="
        digest = hashlib.sha256(self.mail_canary.encode("ascii")).hexdigest()
        fixture = f"Work IQ Ask fixture: {marker} version={self.runtime_version} sha256={digest}"
        deadline = time.monotonic() + self.timeout
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            while time.monotonic() < deadline:
                body = self.request(logs, "GET", f"{LOGS}/v1/workspaces/{workspace_guid}/query", params={"query": query})
                require(not body.get("error"), "Application Insights returned a partial Work IQ query result.")
                rows = [row[0] for row in body["tables"][0]["rows"]]
                outcomes = {message.removeprefix(expected) for message in rows if message.startswith(expected)}
                if outcomes - {"verified"}:
                    codes = ",".join(code for code in sorted(outcomes) if re.fullmatch(r"[a-z0-9-]{1,60}", code))
                    raise ValueError(f"Work IQ Ask did not verify the requester's delegation ({codes or 'unexpected outcome'}).")
                if any(message.startswith(f"Work IQ Ask evidence: {marker} ") and not message.startswith(expected)
                       for message in rows):
                    raise ValueError("Work IQ Ask evidence came from a different container version.")
                if outcomes == {"verified"} and fixture in rows:
                    return {"runtimeVersion": self.runtime_version, "requesterVerified": True, "fixtureVerified": True}
                time.sleep(self.poll)
        raise TimeoutError("No version-bound App Insights evidence of Work IQ Ask returning the exact fixture.")

    def people_fixture(self) -> tuple[str, str]:
        query = self.env.get("WORK_IQ_PEOPLE_TEST_QUERY", "").strip()
        expected = self.env.get("WORK_IQ_PEOPLE_TEST_DISPLAY_NAME", "").strip()
        if not query or not expected:
            owner = self.request(
                self.graph, "GET", f"{GRAPH}/me",
                params={"$select": "displayName"},
            )
            expected = str(owner.get("displayName") or "").strip()
            require(bool(expected), "The owner has no directory display name.")
            terms = [
                term for term in re.split(r"\s+", expected)
                if len(term) >= 2
            ]
            query = terms[0] if terms else expected
        path = "/users?" + urlencode({
            "$search": f'"displayName:{query}"',
            "$filter": "accountEnabled eq true and userType eq 'Member'",
            "$select": (
                "id,displayName,mail,userPrincipalName,jobTitle,department,"
                "officeLocation,accountEnabled,userType"
            ),
            "$top": "10",
        })
        from configure_work_iq import FOUNDRY_SCOPE

        with self.auth.get_session(FOUNDRY_SCOPE) as ai:
            pilot, _ = self.work_iq(ai)
            result, = pilot.fetch(ai, [path])
        rows = result.get("value") if isinstance(result, dict) else None
        require(isinstance(rows, list), "Work IQ people fixture returned no directory list.")
        exact = [
            row for row in rows
            if str(row.get("displayName") or "").casefold() == expected.casefold()
            and row.get("accountEnabled") is True
        ]
        require(len(exact) == 1, "Work IQ did not resolve one exact employee for the acceptance query.")
        return query, str(exact[0]["displayName"])

    def work_iq_people_evidence(self, marker: str) -> dict:
        require(
            re.fullmatch(r"accept-[a-f0-9]{32}-workiq-people", marker) is not None,
            "Invalid Work IQ people test marker.",
        )
        require(
            re.fullmatch(r"[1-9][0-9]*", self.runtime_version) is not None,
            "Expected runtime version is missing.",
        )
        resource_id, workspace_guid = self.trace_target()
        since = self.started_at.strftime("%Y-%m-%dT%H:%M:%S")
        prefix = f"Work IQ people evidence: {marker} "
        query = (
            f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
            f"and TimeGenerated >= datetime({since}) "
            f"| where Message startswith {json.dumps(prefix)} "
            "| project Message | take 20"
        )
        deadline = time.monotonic() + self.timeout
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            while time.monotonic() < deadline:
                body = self.request(
                    logs, "GET",
                    f"{LOGS}/v1/workspaces/{workspace_guid}/query",
                    params={"query": query},
                )
                require(not body.get("error"), "Application Insights returned a partial Work IQ people query.")
                messages = [row[0] for row in body["tables"][0]["rows"]]
                verified = [
                    message for message in messages
                    if message.startswith(
                        f"{prefix}version={self.runtime_version} "
                        "route=workiq "
                    )
                    and re.search(r"\scount=([1-9][0-9]*)\s+outcome=verified$", message)
                ]
                if verified:
                    require(
                        len(verified) == 1,
                        "Multiple Work IQ people searches matched the same acceptance marker.",
                    )
                    count = int(re.search(r"\scount=([1-9][0-9]*)\s", verified[0]).group(1))
                    return {
                        "runtimeVersion": self.runtime_version,
                        "route": "workiq",
                        "count": count,
                    }
                failed = [
                    message for message in messages
                    if message.startswith(
                        f"{prefix}version={self.runtime_version} outcome="
                    )
                ]
                if failed:
                    raise ValueError(failed[-1].removeprefix(prefix))
                time.sleep(self.poll)
        raise TimeoutError(
            "No version-bound App Insights evidence of the hired agent's Work IQ people search."
        )

    def skill_evidence(self, marker: str, expected: str) -> dict:
        require(re.fullmatch(r"[a-z][a-z0-9-]{0,60}", expected) is not None,
                "Expected Agent Skill name is invalid.")
        prefix = f"Skill execution evidence: {marker} skill="
        resource_id, workspace_guid = self.trace_target()
        since = self.started_at.strftime("%Y-%m-%dT%H:%M:%S")
        query = (
            f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
            f"and TimeGenerated >= datetime({since}) "
            f"| where Message startswith {json.dumps(prefix)} | distinct Message"
        )
        deadline = time.monotonic() + self.timeout
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            while time.monotonic() < deadline:
                body = self.request(logs, "GET", f"{LOGS}/v1/workspaces/{workspace_guid}/query",
                                    params={"query": query})
                require(not body.get("error"), "Application Insights returned a partial skill query result.")
                names = {row[0].removeprefix(prefix) for row in body["tables"][0]["rows"]}
                if names:
                    require(expected in names, f"Required Agent Skill was not invoked: {expected}")
                    return {"name": expected, "names": sorted(names), "invoked": True}
                time.sleep(self.poll)
        raise TimeoutError(f"No Application Insights evidence for Agent Skill {expected}.")

    def work_iq_operation_evidence(self, marker: str, label: str, detail: str = "") -> None:
        stem = f"{label} evidence: {marker} "
        prefix = f"{stem}version={self.runtime_version} "
        require(re.fullmatch(r"[1-9][0-9]*", self.runtime_version) is not None, "Expected runtime version is missing.")
        resource_id, workspace_guid = self.trace_target()
        since = self.started_at.strftime("%Y-%m-%dT%H:%M:%S")
        query = (
            f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
            f"and TimeGenerated >= datetime({since}) "
            f"| where Message startswith {json.dumps(stem)} | distinct Message"
        )
        deadline = time.monotonic() + self.timeout
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            while time.monotonic() < deadline:
                body = self.request(logs, "GET", f"{LOGS}/v1/workspaces/{workspace_guid}/query", params={"query": query})
                require(not body.get("error"), f"Application Insights returned a partial {label} query result.")
                rows = {row[0] for row in body["tables"][0]["rows"]}
                require(all(message.startswith(prefix) for message in rows),
                        f"{label} evidence came from a different container version.")
                if rows:
                    require(rows == {f"{prefix}{detail}route=workiq outcome=verified"},
                            f"{label} did not verify a Work IQ-only outcome.")
                    return
                time.sleep(self.poll)
        raise TimeoutError(f"No version-bound Application Insights evidence for {label}.")

    def calendar_evidence(self, marker: str) -> dict:
        self.work_iq_operation_evidence(marker, "Calendar availability")
        return {"runtimeVersion": self.runtime_version, "agentIdentityVerified": True, "route": "workiq"}

    def calendar_fixture(self) -> tuple[str, datetime, datetime, str]:
        me = self.request(self.graph, "GET", f"{GRAPH}/me", params={"$select": "id,mail,userPrincipalName"})
        require(me.get("id") == self.env["AGENT_OWNER_ID"] and me["id"] != self.agent,
                "The calendar fixture must belong to the verified developer, not the agent.")
        address = (me.get("mail") or me.get("userPrincipalName") or "").casefold()
        domains = {value.strip().casefold() for value in self.env.get("ORGANIZATION_INTERNAL_DOMAINS", "").split(",")
                   if value.strip()}
        require("@" in address and address.rpartition("@")[2] in domains,
                "The developer's calendar fixture is not in a verified internal domain.")
        zone = ZoneInfo(self.env.get("DEFAULT_TIMEZONE", "Asia/Tokyo"))
        today = datetime.now(zone).replace(hour=9, minute=0, second=0, microsecond=0)
        # Prefer an upcoming workday. A recent workday can be compared without creating test events.
        for offset in (*range(1, 8), *range(0, -8, -1)):
            start = today + timedelta(days=offset)
            if start.weekday() > 4:
                continue
            end = start + timedelta(hours=9)
            packet = self.request(self.graph, "POST", f"{GRAPH}/me/calendar/getSchedule", json={
                "schedules": [address], "startTime": graph_utc(start), "endTime": graph_utc(end),
                "availabilityViewInterval": 30,
            })
            rows = packet.get("value") or []
            require(len(rows) == 1 and rows[0].get("scheduleId", "").casefold() == address and not rows[0].get("error"),
                    "Graph did not return an availability fixture for the verified developer.")
            view = rows[0].get("availabilityView")
            require(isinstance(view, str) and re.fullmatch(r"[0-4]{18}", view) is not None,
                    "The owner's Graph calendar returned an incomplete availability view.")
            if view.count("0") >= 2 and view.count("2") >= 2:
                return address, start, end, view
        raise ValueError("The developer's calendar has no test workday with both free and busy slots; no test sent.")

    def monitor(self) -> dict[str, int]:
        resource_id, workspace_guid = self.trace_target()
        since = self.started_at.strftime("%Y-%m-%dT%H:%M:%S")
        query = (
            f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
            f"and TimeGenerated >= datetime({since}) "
            '| where Message startswith "Acceptance turn completed: " '
            '| extend Marker=extract(@"^Acceptance turn completed: (accept-[0-9a-f]{32}-[a-z][a-z0-9-]{0,40})$", 1, Message) '
            f"| where Marker startswith {json.dumps(self.run_id + '-')} "
            "| summarize TraceCount=count() by Marker"
        )
        deadline = time.monotonic() + self.timeout
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            while time.monotonic() < deadline:
                result = self.request(logs, "GET", f"{LOGS}/v1/workspaces/{workspace_guid}/query",
                                      params={"query": query})
                require(not result.get("error"), "Application Insights returned a partial query result.")
                matches = {marker: count for marker, count in result["tables"][0]["rows"]}
                if self.completed_markers <= set(matches):
                    return {marker: matches[marker] for marker in sorted(self.completed_markers)}
                time.sleep(self.poll)
        raise TimeoutError("Application Insights did not return every completed Teams test marker.")

    def runtime_evidence(self, marker: str) -> dict:
        require(re.fullmatch(r"[1-9][0-9]*", self.runtime_version) is not None,
                "Expected runtime version is missing.")
        resource_id, workspace_guid = self.trace_target()
        since = self.started_at.strftime("%Y-%m-%dT%H:%M:%S")
        deadline = time.monotonic() + self.timeout
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            while time.monotonic() < deadline:
                operations = self.request(
                    logs, "GET", f"{LOGS}/v1/workspaces/{workspace_guid}/query",
                    params={"query": (
                        f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
                        f"and TimeGenerated >= datetime({since}) "
                        f"| where Message == {json.dumps('Acceptance turn completed: ' + marker)} "
                        "| where isnotempty(OperationId) "
                        "| extend TraceIdentity=tostring(Properties['microsoft.gen_ai.main_agent.id']) "
                        "| distinct OperationId, TraceIdentity"
                    )},
                )
                rows = operations["tables"][0]["rows"]
                operation_ids = [row[0] for row in rows]
                require(len(operation_ids) <= 1, "Multiple runtime operations completed the same acceptance marker.")
                trace_versions = {
                    match.group(1)
                    for row in rows
                    if len(row) > 1 and isinstance(row[1], str)
                    and (match := re.search(r":([1-9][0-9]*)$", row[1]))
                }
                if trace_versions:
                    require(trace_versions <= {self.runtime_version},
                            f"Teams turn ran on an unexpected container version: {sorted(trace_versions)}")
                    if trace_versions == {self.runtime_version}:
                        return {"runtimeVersion": self.runtime_version}
                if operation_ids:
                    versions = self.request(
                        logs, "GET", f"{LOGS}/v1/workspaces/{workspace_guid}/query",
                        params={"query": (
                            f"AppRequests | where _ResourceId =~ {json.dumps(resource_id)} "
                            f"and TimeGenerated >= datetime({since}) "
                            f"and OperationId == {json.dumps(operation_ids[0])} "
                            "| extend Version=tostring(Properties['agent.version']) "
                            "| where isnotempty(Version) | distinct Version"
                        )},
                    )
                    actual = {row[0] for row in versions["tables"][0]["rows"]}
                    require(actual <= {self.runtime_version},
                            f"Teams turn ran on an unexpected container version: {sorted(actual)}")
                    if actual == {self.runtime_version}:
                        return {"runtimeVersion": self.runtime_version}
                time.sleep(self.poll)
        raise TimeoutError("Application Insights did not bind this Teams turn to the expected runtime version.")

    def meeting(self, marker: str) -> None:
        owner = self.env["AGENT_OWNER_UPN"]
        create_marker = marker + "-create"
        created = {
            "id": "meeting-create", "tools": ["create_calendar_event"],
            "prompt": (
                "先ほどの会議候補の先頭で、あなたと私の30分の会議を実際に作成し、私を招待してください。"
                f"私のメールアドレスは {owner} です。私は本人として日程と招待を承認します。"
                f"会議件名は正確に {create_marker} とし、回答にも {{marker}} を含めてください。"
                "第三者は招待しません。"
            ),
        }
        self.case(created)
        event = None
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            events = self.collection(self.graph, f"{GRAPH}/me/events",
                                     params={"$filter": f"subject eq '{escaped(self.run_id + '-meeting-create')}'"})
            if events:
                require(len(events) == 1, "Multiple test meetings were created.")
                event = events[0]
                break
            time.sleep(self.poll)
        require(event is not None, "The test meeting invitation never arrived in the owner's calendar.")
        organizer = (event.get("organizer") or {}).get("emailAddress") or {}
        require(organizer.get("address", "").lower() == self.env["AGENT_UPN"].lower(),
                "Meeting was not organized by the AI teammate.")
        require(bool(event.get("start", {}).get("dateTime")) and bool(event.get("end", {}).get("dateTime")),
                "Meeting has no scheduled start/end.")
        start = datetime.fromisoformat(event["start"]["dateTime"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(event["end"]["dateTime"].replace("Z", "+00:00"))
        require((end - start).total_seconds() == 1800, "Test meeting must last exactly 30 minutes.")
        attendees = {(item.get("emailAddress") or {}).get("address", "").lower()
                     for item in event.get("attendees", [])}
        require(owner.lower() in attendees and attendees <= {owner.lower(), self.env["AGENT_UPN"].lower()},
                "Test meeting must invite the owner only, not third parties.")
        cleanup = {
            "id": "meeting-cancel", "tools": ["cancel_calendar_event"],
            "prompt": f"先ほど登録した会議 {self.run_id}-meeting-create を取り消してください。"
                      "その取り消しは承認します。ほかの予定は変更せず、回答に確認番号 {marker} を入れてください。",
        }
        self.case(cleanup)
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            response = self.graph.get(f"{GRAPH}/me/events/{quote(event['id'], safe='')}", timeout=60)
            if response.status_code == 404:
                return
            response.raise_for_status()
            if response.json().get("isCancelled") is True:
                return
            time.sleep(self.poll)
        raise TimeoutError("The test meeting was not cancelled; inspect the marked calendar event.")

    def schedule(self, marker: str, sent_at: str) -> None:
        time.sleep(150)
        name = f"{self.env['AGENT_NAME']}-schedule"
        url = f"{self.env['FOUNDRY_PROJECT_ENDPOINT'].rstrip('/')}/routines/{name}"
        headers = {"Foundry-Features": "Routines=V2Preview"}
        with self.auth.get_session("https://ai.azure.com/.default") as ai:
            routine = self.request(ai, "GET", f"{url}?api-version=v1", headers=headers)
            action = routine.get("action") or {}
            require(routine.get("enabled") is True
                    and (routine.get("authorization") or {}).get("identity") == "agent"
                    and action.get("agent_name") == self.env["AGENT_NAME"]
                    and action.get("type") == "invoke_agent_invocations_api"
                    and action.get("input") == {"type": "schedule_tick"},
                    "The native schedule routine does not match the agent-identity tick contract.")
            dispatched = self.request(ai, "POST", f"{url}:dispatch_async?api-version=v1", headers=headers, json={})
            dispatch_id = dispatched.get("dispatch_id")
            require(bool(dispatch_id), "Native routine did not return a correlated dispatch ID.")
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                runs = self.request(ai, "GET", f"{url}/runs?api-version=v1&limit=100", headers=headers)
                matched = [run for run in runs.get("data", []) if run.get("dispatch_id") == dispatch_id]
                require(not any(run.get("phase") in {"failed", "cancelled"} for run in matched),
                        "The native schedule routine dispatch failed.")
                if any(run.get("phase") == "completed" and run.get("error_status_code") is None for run in matched):
                    turn = self.wait_turn(marker, "schedule")
                    assert_case({"id": "schedule-run", "tools": ["web_search|websearch"], "links": True},
                                turn, self.prefix, marker)
                    self.wait_reply(turn, sent_at)
                    return
                time.sleep(self.poll)
        raise TimeoutError("No completed Foundry routine dispatch and correlated Teams schedule result.")

    def routine(self) -> None:
        title = self.run_id + "-routine"
        inspected = self.case({
            "id": "routine-list", "tools": ["list_schedules"],
            "prompt": f"私が登録した定期予定の一覧を見て、名前が {title} のものだけ教えてください。"
                      "名前と繰り返し頻度が分かればよく、変更は不要です。確認番号 {marker} も添えてください。",
        })
        turn = self.wait_turn(inspected["marker"])
        listed = plain(turn[f"{self.prefix}_response"])
        saved = title in listed and bool(re.search(r"毎日|daily", listed, re.I))
        self.case({
            "id": "routine-delete", "tools": ["delete_schedule"],
            "prompt": f"タイトルが正確に {title} の定期予定1件だけを取り消してください。"
                      "これは取り消しの承認です。該当するものがなければ何も消さないでください。"
                      "回答に確認番号 {marker} を含めてください。",
        })
        confirmed = self.case({
            "id": "routine-verify", "tools": ["list_schedules"],
            "prompt": f"定期予定の一覧で、タイトルが正確に {title} のものが消えたか確認してください。"
                      "無ければ REMOVED、残っていれば STILL PRESENT とだけ回答してください。"
                      "確認番号 {marker} を添え、ほかの予定は出しません。",
        })
        turn = self.wait_turn(confirmed["marker"])
        removed = plain(turn[f"{self.prefix}_response"])
        require(saved, "The new routine was not listed with a daily recurrence.")
        require("REMOVED" in removed and "STILL PRESENT" not in removed,
                "The exact test routine was not removed; inspect the marked schedule.")

    def case(self, case: dict) -> dict:
        marker = self.run_id + "-" + case["id"]
        prompt = case["prompt"].replace("{marker}", marker)
        prompt = (
            prompt.replace("{customSkillName}", self.custom_skill_name)
            .replace("{customSkillTrigger}", self.custom_skill_trigger)
            .replace("{customSkillCanary}", self.custom_skill_canary)
        )
        if case["id"] in {"internal-mail", "owner-chat"}:
            recipient = self.env["AGENT_OWNER_UPN"]
            domain = recipient.rpartition("@")[2].casefold()
            internal_domains = {value.strip().casefold() for value in self.env.get("ORGANIZATION_INTERNAL_DOMAINS", "").split(",")}
            require(bool(domain) and domain in internal_domains, "The test recipient is not a verified internal owner.")
            prompt = prompt.replace("{owner}", recipient)
        if case["id"] == "internal-mail":
            prompt = prompt.replace("{mailCanary}", self.mail_canary)
        elif case["id"] == CALENDAR_CASE:
            address, start, end, expected_view = self.calendar_fixture()
            expected_slots = calendar_slots(start, expected_view)
            prompt = (prompt.replace("{calendarAddress}", address)
                      .replace("{calendarDate}", start.strftime("%Y-%m-%d"))
                      .replace("{calendarFreeStart}", expected_slots[0][0])
                      .replace("{calendarFreeEnd}", expected_slots[0][1])
                      .replace("{calendarBusyStart}", expected_slots[1][0])
                      .replace("{calendarBusyEnd}", expected_slots[1][1])
                      .replace("{calendarStart}", start.isoformat())
                      .replace("{calendarEnd}", end.isoformat()))
        elif case["id"] == "workiq-people":
            query, self.people_expected_name = self.people_fixture()
            prompt = prompt.replace("{peopleQuery}", query)
        elif case["id"] in {"mail-retrieve", "workiq-ask"}:
            prompt = prompt.replace("{mailSubject}", self.run_id + "-internal-mail")
        elif case["id"] == "routine":
            zone = self.env.get("DEFAULT_TIMEZONE", "Asia/Tokyo")
            start = datetime.now(ZoneInfo(zone)) + timedelta(hours=4)
            prompt = (prompt.replace("{routineTime}", start.strftime("%H:%M"))
                      .replace("{routineDate}", start.strftime("%Y-%m-%d")).replace("{routineZone}", zone))
        elif case["id"] == "dataverse":
            require(bool(self.teammate_name), "The Dataverse master row has no name to cross-check.")
            prompt = prompt.replace("{prefix}", self.prefix).replace("{agentKey}", self.key)
        if case["id"] != "welcome":
            require(marker in prompt, "Every measured prompt must carry its natural confirmation ID.")
        skill_trigger = str(case.get("skillTrigger") or "").replace(
            "{customSkillTrigger}", self.custom_skill_trigger
        )
        if skill_trigger:
            require(
                skill_trigger in prompt,
                f"{case['id']}: prompt no longer contains its declared Skill trigger.",
            )
        sent = self.request(self.graph, "POST", f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages",
                            json={"body": {"contentType": "text", "content": prompt}})
        self.last_sent = {"id": case["id"], "marker": marker, "messageId": sent["id"]}
        if case["id"] == "welcome":
            name = self.env["AGENT_DISPLAY_NAME"]
            welcome = self.env.get("TEAMMATE_WELCOME_MESSAGE") or (
                f"こんにちは、{name}です。予定の調整、メール、資料作りをお手伝いします。"
                "今日片づけたいことをひとつ教えてください。"
            )
            reply = self.wait_agent_message(sent["createdDateTime"], welcome)
            print("PASS: welcome (/help returned the configured greeting).", flush=True)
            return {**self.last_sent, "status": "passed", "replyId": reply["id"]}
        print(f"Sent {case['id']} ({sent['id']}); waiting for the correlated Teams reply and Hub turn.", flush=True)
        turn = self.wait_turn(marker)
        ask_evidence = self.work_iq_ask_evidence(marker) if case["id"] == "workiq-ask" else None
        people_evidence = (
            self.work_iq_people_evidence(marker)
            if case["id"] == "workiq-people"
            else None
        )
        availability = self.calendar_evidence(marker) if case["id"] == CALENDAR_CASE else None
        expected_skill = str(case.get("skill") or "").replace(
            "{customSkillName}", self.custom_skill_name
        )
        skill = self.skill_evidence(marker, expected_skill) if expected_skill else None
        assert_case(case, turn, self.prefix, marker)
        reply = self.wait_reply(turn, sent["createdDateTime"])
        self.last_sent.update(replyId=reply["id"], hubTurn=turn[f"{self.prefix}_name"])
        self.completed_markers.add(marker)
        runtime = self.runtime_evidence(marker) if self.runtime_version else None
        if case["id"] == CALENDAR_CASE:
            assert_calendar_reply(marker, expected_slots, reply)
        elif case["id"] == "dataverse":
            require(plain(self.teammate_name) in plain(turn[f"{self.prefix}_response"]),
                    "The answer does not match the name read independently from Dataverse.")
        elif case["id"] in {"mail-retrieve", "workiq-ask"}:
            require(self.mail_canary in plain(turn[f"{self.prefix}_response"]),
                    "The reply does not contain the value read from the exact test email.")
        elif case["id"] == "workiq-people":
            require(
                plain(self.people_expected_name) in plain(turn[f"{self.prefix}_response"]),
                "The reply does not contain the employee resolved independently through Work IQ.",
            )
        elif case["id"] == "custom-skill-use":
            require(
                self.custom_skill_canary in plain(turn[f"{self.prefix}_response"]),
                "The next turn did not follow the conversation-created Custom Skill.",
            )
        if case["id"] == "news-web":
            urls = tuple(
                dict.fromkeys(
                    re.findall(
                        r"https://[^\s<>\"')\]]+",
                        turn[f"{self.prefix}_response"] or "",
                    )
                )
            )
            require(len(urls) >= 2, "The news step did not establish two reusable source URLs.")
            self.case_contexts[case["id"]] = {"urls": urls}
        if case.get("feedbackProposal"):
            require(
                re.search(
                    r"承認|OK|了解|よければ.*返信|この内容で",
                    plain(turn[f"{self.prefix}_response"] or ""),
                    re.I,
                ) is not None,
                "The feedback proposal did not ask for an explicit approval.",
            )
            require(
                not self.feedback_rows(marker),
                "Feedback was written before the proposal was explicitly approved.",
            )
            self.case_contexts[case["id"]] = {"marker": marker}
        if context_id := case.get("contextFrom"):
            require(
                context_id in self.case_contexts,
                f"The {context_id} step did not establish reusable conversation context.",
            )
        required_urls = tuple(
            self.case_contexts.get(str(case.get("contextFrom")), {}).get("urls") or ()
        )
        delivered_document = self.document(marker, sent["createdDateTime"], reply) if case.get("document") else None
        delivered_profile_photo = (
            self.image(sent["createdDateTime"], reply)
            if case.get("profilePhotoReply")
            else None
        )
        if delivered_profile_photo:
            require(
                delivered_profile_photo["sha256"]
                == self.expected_profile_photo_sha256,
                "Teams did not receive the exact profile photo read from the agent user.",
            )
        bold_text = str(case.get("markdownBold") or "")
        if bold_text:
            body = str((reply.get("body") or {}).get("content") or "")
            require(
                f"**{bold_text}**"
                in str(turn[f"{self.prefix}_response"] or ""),
                "The outgoing Hub response did not retain the requested bold Markdown.",
            )
            require(
                bool(re.search(
                    rf"<(?:strong|b)\b[^>]*>\s*{re.escape(bold_text)}\s*</(?:strong|b)>",
                    body,
                    re.I,
                )),
                "Teams did not render the requested bold Markdown.",
            )
        delivered_presentation = (
            self.presentation(
                marker,
                sent["createdDateTime"],
                reply,
                expected_slides=case.get("presentationSlides", 3),
                speaker_notes=case.get("presentationNotes") is True,
                use_conversation_image=case["id"] == "presentation-history",
                required_urls=required_urls,
            )
            if case.get("presentation")
            else None
        )
        delivered_image = self.image(sent["createdDateTime"], reply) if case.get("image") else None
        if case.get("schedule"):
            self.schedule(marker, sent["createdDateTime"])
        result = {**self.last_sent, "status": "passed"}
        if runtime:
            result.update(runtime)
        if availability:
            result["calendarAvailability"] = {**availability, "matchedSlots": len(expected_slots)}
        if skill:
            self.wait_skill(skill["name"])
            result["skillEvidence"] = skill
        if ask_evidence:
            result["workIqAsk"] = ask_evidence
        if people_evidence:
            result["workIqPeople"] = people_evidence
        if delivered_image:
            result["image"] = delivered_image
        if delivered_document:
            result["document"] = delivered_document
        if delivered_presentation:
            result["presentation"] = delivered_presentation
        if delivered_profile_photo:
            result["profilePhotoReply"] = delivered_profile_photo
        if case.get("customSkill") == "create":
            result["customSkill"] = self.verify_custom_skill_created()
        if case["id"] == "internal-mail":
            self.work_iq_operation_evidence(marker, "Mail send")
            mail = self.received_mail(marker, sent["createdDateTime"])
            result["receivedMailId"] = mail["id"]
            if self.use_work_iq:
                version = self.work_iq_mail(marker, mail["internetMessageId"])
                result["workIq"] = {"tool": "fetch", "toolboxVersion": version}
        elif case["id"] in {"meeting-create", "meeting-cancel"}:
            self.work_iq_operation_evidence(marker, "Calendar write", f"operation={case['id'][8:]} ")
        elif case["id"] == "owner-chat":
            posted = self.wait_agent_message(sent["createdDateTime"], f"通知 {marker}", exclude_id=reply["id"])
            result["postedMessageId"] = posted["id"]
        elif case["id"] == "skill-recommendation":
            skill = self.wait_skill("meeting-follow-up")
            result["hubSkillId"] = skill[f"{self.prefix}_skillid"]
        elif case.get("feedback"):
            feedback_marker = marker
            context_id = str(case.get("feedbackMarkerFrom") or "")
            if context_id:
                feedback_marker = str(
                    self.case_contexts.get(context_id, {}).get("marker") or ""
                )
                require(
                    bool(feedback_marker),
                    "The approved feedback step did not retain its proposal marker.",
                )
            result["feedback"] = self.feedback(
                feedback_marker,
                expected_purpose=int(case.get("feedbackPurpose", 2)),
                expected_category=int(case.get("feedbackCategory", 3)),
            )
        print(f"PASS: {case['id']} (reply and Hub turn match).", flush=True)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--env", type=Path)
    parser.add_argument("--execute", action="store_true")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--case",
        choices=sorted(REQUIRED_CASES | OPTIONAL_CASES),
        help="Run one stage; a dependent prerequisite is included when required.",
    )
    selection.add_argument(
        "--scenario",
        help="Run one business-flow scenario defined by regression/scenarios.json.",
    )
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--runtime-version", help="Expected active Foundry version for identity-bound tool evidence.")
    parser.add_argument(
        "--baseline",
        action="store_true",
        help=(
            "Measure an existing target's pre-upgrade cases without requiring "
            "the current scenarios or setup evidence."
        ),
    )
    args = parser.parse_args()
    target = args.target.resolve()
    scope = args.case or (
        f"scenario:{args.scenario}" if args.scenario else "full"
    )
    report = {"status": "unmeasured", "scope": scope, "results": []}
    test = None
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from run_first_stage import approval, skill_root

        root = skill_root(target)
        sys.path.insert(0, str(root / "scripts"))
        from scaffold_ai_teammate import load_dotenv

        env = load_dotenv(args.env or target / ".env")
        cases = json.loads((target / "regression" / "first-stage.json").read_text(encoding="utf-8"))["cases"]
        scenario_path = target / "regression" / "scenarios.json"
        scenarios = (
            json.loads(
                scenario_path.read_text(encoding="utf-8")
            )["scenarios"]
            if scenario_path.is_file() and not args.baseline
            else []
        )
        ids = {case["id"] for case in cases}
        require(bool(cases) and len(cases) == len(ids), "The acceptance case IDs must be unique.")
        require(
            args.baseline
            or REQUIRED_CASES <= ids <= REQUIRED_CASES | OPTIONAL_CASES,
            "First-stage suite must contain every mandatory acceptance case, exactly once.",
        )
        require(
            args.baseline or bool(scenarios),
            "The current first-stage suite requires regression/scenarios.json.",
        )
        require(
            not args.baseline or not args.scenario,
            "--baseline measures the existing suite and cannot select a new scenario.",
        )
        require(all(not case.get("enabledBy") for case in cases
                    if case["id"] in REQUIRED_CASES - {"image", "presentation-history"}),
                "Mandatory acceptance cases cannot be disabled.")
        scenario_ids = {scenario["id"] for scenario in scenarios}
        require(
            len(scenario_ids) == len(scenarios),
            "Business-flow scenarios must have unique IDs.",
        )
        for scenario in scenarios:
            steps = scenario.get("steps") or []
            require(
                len(steps) >= 2
                and len(set(steps)) == len(steps)
                and all(step in ids for step in steps),
                f"Scenario {scenario['id']} references invalid or duplicate steps.",
            )
            positions = [
                next(
                    index
                    for index, case in enumerate(cases)
                    if case["id"] == step
                )
                for step in steps
            ]
            require(
                positions
                == list(range(positions[0], positions[0] + len(positions))),
                f"Scenario {scenario['id']} must exercise consecutive turns.",
            )
        selected_scenario = None
        if args.scenario:
            matches = [
                scenario
                for scenario in scenarios
                if scenario["id"] == args.scenario
            ]
            require(
                len(matches) == 1,
                f"Unknown business-flow scenario: {args.scenario}",
            )
            selected_scenario = matches[0]
        require(args.timeout > 0, "--timeout must be positive.")
        if args.case in {"mail-retrieve", "workiq-ask"}:
            cases = [case for case in cases if case["id"] in {"internal-mail", args.case}]
        elif args.case == "presentation-history":
            cases = [case for case in cases if case["id"] in {"image", "presentation-history"}]
        elif args.case == "presentation-brief":
            cases = [
                case
                for case in cases
                if case["id"] in {"news-web", "presentation-brief"}
            ]
        elif args.case == "custom-skill-use":
            cases = [
                case
                for case in cases
                if case["id"] in {
                    "custom-skill-create",
                    "custom-skill-use",
                }
            ]
        elif args.case:
            cases = [case for case in cases if case["id"] == args.case]
        elif selected_scenario:
            selected = set(selected_scenario["steps"])
            cases = [case for case in cases if case["id"] in selected]
        elif args.baseline:
            cases = list(cases)
        else:
            cases = [case for case in cases if case["id"] in REQUIRED_CASES]
        require(not args.case or any(case["id"] == args.case for case in cases),
                "The requested acceptance case is not defined in this suite.")
        if not args.execute:
            print(json.dumps(cases, ensure_ascii=False, indent=2))
            return 0
        evidence = approval(target)
        require(evidence["hiredUserId"] == env.get("AGENTIC_USER_ID"), "Approval belongs to another agent user.")
        for key in ("AGENT_DISPLAY_NAME", "AGENTIC_USER_ID", "AGENT_INSTANCE_APP_ID", "AGENT_OWNER_ID", "AGENT_OWNER_UPN", "AGENT_UPN", "DATAVERSE_URL",
                    "PUBLISHER_PREFIX", "EVAL_AGENT_KEY", "AZURE_SUBSCRIPTION_ID", "AZURE_RESOURCE_GROUP", "AGENT_NAME"):
            require(bool(env.get(key)), f"Missing {key}")
        require(bool(re.fullmatch(r"[a-z][a-z0-9_]*", env["PUBLISHER_PREFIX"])), "Invalid publisher prefix.")
        require(
            bool(env.get("TEAMS_E2E_GRAPH_CLIENT_ID")),
            "TEAMS_E2E_GRAPH_CLIENT_ID is required for owner-only delegated Teams E2E.",
        )
        require(env.get("IMAGE_GENERATION_ENABLED", "").lower() in {"true", "false"},
                "IMAGE_GENERATION_ENABLED must record the user's explicit answer.")
        require(env.get("WORK_IQ_ACCEPTANCE", "false").strip().lower() in {"true", "false"},
                "WORK_IQ_ACCEPTANCE must be true or false.")
        os.environ.update(env)
        sys.path.insert(0, str(root.parent / "standard" / "scripts"))
        auth = importlib.import_module("auth_helper")
        from check_teams_e2e_consent import inspect

        with auth.get_session(GRAPH_SCOPE) as consent_graph:
            consent = inspect(
                consent_graph,
                client_id=env["TEAMS_E2E_GRAPH_CLIENT_ID"],
                owner_id=env["AGENT_OWNER_ID"],
            )
        require(
            consent["ready"]
            and consent["ownerBound"]
            and not consent["tenantWideGrant"]
            and not consent["adminConsentRequiredByScope"],
            "The Teams E2E client must have complete owner-only delegated User consent.",
        )
        test = Acceptance(env, auth, args.timeout)
        report["runId"] = test.run_id
        full_run = not args.case and not args.scenario
        if (
            args.runtime_version
            or full_run
            or args.scenario
            or args.case in {CALENDAR_CASE, "workiq-ask"}
        ):
            from publish_foundry_autopilot import foundry_request, latest_version_number

            base, name = env["FOUNDRY_PROJECT_ENDPOINT"].rstrip("/"), env["AGENT_NAME"]
            api = env.get("FOUNDRY_API_VERSION") or "2025-11-15-preview"
            version = args.runtime_version or str(latest_version_number(base, name, api))
            require(re.fullmatch(r"[1-9][0-9]*", version) is not None, "Expected active Foundry version is invalid.")
            current = foundry_request("GET", f"{base}/agents/{name}/versions/{version}?api-version={api}")
            require(current.get("status") == "active"
                    and (current.get("blueprint") or {}).get("client_id") == evidence["blueprintClientId"],
                    "The expected runtime is not an active version of the approved template.")
            if args.case == "workiq-ask":
                require(bool(current.get("definition", {}).get("environment_variables", {}).get(
                    "WORK_IQ_RUNTIME_TOOLBOX_VERSION")), "The expected runtime does not have a Work IQ catalog pin.")
            test.runtime_version = version
            report["runtimeVersion"] = version
        test.connect(
            require_skills=full_run
            or bool(args.scenario)
            or any(bool(case.get("skill")) for case in cases)
        )
        profile_photo_case = any(
            case["id"] == "profile-photo-reply" and not args.baseline
            for case in cases
        )
        if (full_run or profile_photo_case) and not args.baseline:
            report["results"].append(
                {
                    "id": "profile-photo",
                    "status": "passed",
                    **test.profile_photo(target / "assets" / "profile.png"),
                }
            )
        for case in cases:
            if case.get("enabledBy") and env.get(case["enabledBy"], "").lower() != "true":
                require(
                    not args.case and not args.scenario,
                    f"{scope} is disabled by the user's decision.",
                )
                report["results"].append({"id": case["id"], "status": "disabled-by-user"})
                continue
            try:
                report["results"].append(test.case(case))
            except ArtifactAccessDenied as exc:
                if args.case:
                    raise
                report["results"].append({**(test.last_sent or {}), "id": case["id"],
                                          "status": "blocked", "error": str(exc)})
                print(f"BLOCKED: {case['id']}: {exc}", file=sys.stderr)
                continue
            if case["id"] == "workiq-calendar":
                test.meeting(test.run_id + "-meeting")
                report["results"].append({"id": "meeting-create-cancel", "status": "passed"})
            if case["id"] == "routine":
                test.routine()
                report["results"].append({"id": "routine-register-list-cancel", "status": "passed"})
        statuses = {
            result["id"]: result["status"]
            for result in report["results"]
            if result.get("id")
        }
        active_scenarios = (
            []
            if args.baseline
            else
            scenarios
            if full_run
            else [selected_scenario]
            if selected_scenario
            else []
        )
        for scenario in active_scenarios:
            scenario_statuses = [
                statuses.get(step, "missing")
                for step in scenario["steps"]
            ]
            status = (
                "disabled-by-user"
                if "disabled-by-user" in scenario_statuses
                else "passed"
                if scenario_statuses
                and all(value == "passed" for value in scenario_statuses)
                else "blocked"
            )
            report["results"].append(
                {
                    "id": f"scenario-{scenario['id']}",
                    "status": status,
                    "steps": scenario["steps"],
                }
            )
        if any(
            case["id"] == "custom-skill-create" for case in cases
        ):
            report["cleanup"] = test.cleanup_custom_skill()
        if args.case or args.scenario:
            if test.completed_markers:
                report["results"].append({"id": "app-insights", "status": "passed", "traces": test.monitor()})
            require(
                not any(
                    result["status"] == "blocked"
                    for result in report["results"]
                ),
                "The selected case or business-flow scenario is blocked.",
            )
            report["status"] = (
                "scenario-passed" if args.scenario else "case-passed"
            )
            return 0
        presence = test.request(test.graph, "GET", f"{GRAPH}/users/{test.agent}/presence")
        require(presence.get("availability") in ("Available", "Busy", "DoNotDisturb"),
                f"Teams presence is not online: {presence.get('availability')}")
        report["results"].append({"id": "presence", "status": "passed", "availability": presence["availability"]})
        report["results"].append({"id": "app-insights", "status": "passed", "traces": test.monitor()})
        require(not any(result["status"] == "blocked" for result in report["results"]),
                "Full acceptance is blocked; inspect the individual case results.")
        report["status"] = "passed"
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, RequestException) as exc:
        report["error"] = str(exc)
        if test is not None and test.last_sent:
            report["lastSent"] = test.last_sent
            try:
                report["cleanup"] = test.cleanup_custom_skill()
            except (OSError, ValueError, RequestException) as cleanup_error:
                report["cleanupError"] = str(cleanup_error)
        print(f"NOT COMPLETE: {exc}", file=sys.stderr)
        return 2
    finally:
        if args.execute:
            directory = target / "regression"
            destination = (
                directory / "first-stage-cases" / f"{args.case}.json"
                if args.case
                else directory
                / "first-stage-cases"
                / f"scenario-{args.scenario}.json"
                if args.scenario
                else directory / "first-stage-results.json"
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
