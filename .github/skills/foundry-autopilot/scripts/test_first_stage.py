#!/usr/bin/env python3
"""Real Teams Graph conversations plus correlated evaluation-Hub evidence.

Never substitute a headless test for a Teams conversation. Exit 2 means unmeasured,
not passed. --execute sends test messages only to the selected hired teammate.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import html
import importlib
import io
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse
from zoneinfo import ZoneInfo

from azure.core.exceptions import ClientAuthenticationError
from requests import RequestException, Session

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
ARM = "https://management.azure.com"
REQUIRED_CASES = {"welcome", "conversation", "workiq-calendar", "news-web", "skills-document",
                  "skill-recommendation", "schedule", "image", "internal-mail", "mail-retrieve",
                  "owner-chat", "routine", "dataverse"}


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
        require(any(name.casefold() in tool for name in alternatives.split("|") for tool in tool_names),
                f"{case['id']}: required tool has no verified successful completion: {alternatives}")
    if case["id"] == "conversation":
        require(marker in response, "The final conversation reply does not contain this test's marker.")
        require(bool(re.search(r"[\u2600-\u27bf\U0001f300-\U0001faff]", response)),
                "The introduction did not include the requested emoji.")
    if case["id"] == "workiq-calendar":
        require(len(re.findall(r"\d{1,2}:\d{2}", response)) >= 2, "No two concrete meeting times.")
        require(bool(re.search(r"JST|日本時間|UTC\+0?9|Asia/Tokyo", response)), "No meeting timezone.")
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


def diagnosis(posted: bool, replied: bool, phases: dict[str, int]) -> str:
    if not posted:
        return "graph-post-not-verified"
    if "reply_failed" in phases:
        return "reply-submission-failed"
    if "processing_failed" in phases:
        return "turn-processing-failed"
    if replied and ("reply_submitted" in phases or "completed" in phases):
        return "verified"
    if "reply_submitted" in phases or "completed" in phases:
        return "final-teams-reply-not-verified"
    if replied:
        return "telemetry-not-correlated"
    if "received" in phases:
        return "runtime-received-without-completion"
    return "no-correlated-runtime-evidence"


class Acceptance:
    def __init__(self, env: dict[str, str], auth, timeout: int = 900, poll: int = 5, *, diagnostic: bool = False):
        self.env, self.auth, self.timeout, self.poll = env, auth, timeout, poll
        self.directory = auth.get_session(GRAPH_SCOPE)
        self.graph = self.directory
        if client_id := env.get("TEAMS_E2E_GRAPH_CLIENT_ID", "").strip():
            try:
                token = auth.get_token(GRAPH_SCOPE, client_id=client_id)
            except ClientAuthenticationError as exc:
                raise RuntimeError(
                    "The delegated Teams test client needs consent and the owner's shared browser sign-in."
                ) from exc
            self.graph = Session()
            self.graph.headers["Authorization"] = f"Bearer {token}"
        self.dv = None if diagnostic else auth.get_session(env["DATAVERSE_URL"].rstrip("/") + "/.default")
        self.arm = auth.get_session(f"{ARM}/.default")
        self.prefix = env.get("PUBLISHER_PREFIX", "")
        self.agent = env["AGENTIC_USER_ID"]
        self.key = env.get("EVAL_AGENT_KEY", "")
        self.chat = ""
        self.run_id = "accept-" + uuid.uuid4().hex
        self.last_sent: dict | None = None
        self.started_at = datetime.now(timezone.utc)
        self.completed_markers: set[str] = set()
        self.teammate_name = ""
        self.mail_canary = uuid.uuid4().hex
        self.use_work_iq = env.get("WORK_IQ_ACCEPTANCE", "false").strip().lower() == "true"
        self._work_iq = None
        self._destination = None

    def request(self, session, method: str, url: str, **kwargs):
        response = session.request(method, url, timeout=60, **kwargs)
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
        require(self.dv is not None, "A diagnostics-only run does not have a Hub connection.")
        return self.collection(
            self.dv, f"{self.env['DATAVERSE_URL'].rstrip('/')}/api/data/v9.2/{self.prefix}_{table}",
            params={"$filter": expression, "$top": 100},
        )

    def connect(self, *, require_skills: bool = True, require_hub: bool = True) -> None:
        me = self.request(self.graph, "GET", f"{GRAPH}/me", params={"$select": "id,mail,userPrincipalName"})
        require(me["id"] == self.env["AGENT_OWNER_ID"], "The signed-in test account is not the selected owner.")
        if self.env.get("AGENT_OWNER_UPN"):
            require(self.env["AGENT_OWNER_UPN"].casefold() in
                    {(me.get(field) or "").casefold() for field in ("mail", "userPrincipalName")},
                    "The test recipient address does not belong to the signed-in developer.")
        agent = self.request(self.directory, "GET", f"https://graph.microsoft.com/beta/users/{self.agent}")
        require(bool(agent.get("identityParentId")), "Not a hired agent user.")
        require(agent["identityParentId"] == self.env["AGENT_INSTANCE_APP_ID"], "Hired identity does not match configuration.")
        if require_hub:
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
            pilot.check_connection(self.arm)
            version = pilot.check_toolbox(ai)
            self._work_iq = (pilot, version)
        return self._work_iq

    def work_iq_document(self, token: str, marker: str, scope: str) -> bytes:
        from configure_work_iq import FOUNDRY_SCOPE

        with self.auth.get_session(FOUNDRY_SCOPE) as ai:
            pilot, _ = self.work_iq(ai)
            base = f"/shares/{token}"
            item, share = pilot.fetch(ai, [f"{base}/driveItem", f"{base}?$expand=permission"])
            require(bool(item.get("file")) and item.get("name") == f"{marker}.html",
                    "Work IQ read did not return this turn's exact OneDrive artifact.")
            permission = share.get("permission") or {}
            link = permission.get("link") or {}
            require((item.get("shared") or {}).get("scope") == scope and link.get("scope") == scope
                    and link.get("type") == "view" and permission.get("roles") == ["read"],
                    "The recipient could not verify the exact view-only, non-anonymous sharing scope.")
            blob = pilot.call(ai, "fetch_blob", {"path": f"{base}/driveItem/content"})
        encoded = blob.get("base64Content")
        require(blob.get("statusCode") == 200 and isinstance(encoded, str) and len(encoded) <= 6_666_668,
                "Work IQ did not return bounded file bytes for the same sharing link.")
        data = base64.b64decode(encoded, validate=True)
        require(0 < len(data) == item.get("size") == blob.get("sizeBytes") <= 5_000_000,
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
        expected_scope = "users" if marked else "organization"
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

    def image(self, sent_at: str, reply: dict) -> dict:
        message_url = f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages"
        start, end = graph_time(sent_at), graph_time(reply["createdDateTime"])
        for message in self.collection(self.graph, message_url, params={"$top": 50}):
            sender = (message.get("from") or {}).get("user") or {}
            created = message.get("createdDateTime")
            if sender.get("id") != self.agent or not created or not start <= graph_time(created) <= end:
                continue
            body = (message.get("body") or {}).get("content") or ""
            attachments = message.get("attachments") or []
            urls = re.findall(r'<img\b[^>]*\bsrc=["\']([^"\']+)', body, re.I)
            urls += [item.get("contentUrl") or "" for item in attachments]
            for url in urls:
                match = re.fullmatch(r"data:image/[^;]+;base64,(.+)", url, re.I)
                if match:
                    try:
                        data = base64.b64decode(match[1], validate=True)
                    except (ValueError, binascii.Error):
                        continue
                    if details := image_details(data):
                        return {**details, "messageId": message["id"]}
            if not urls and not re.search(r"<img\b", body, re.I):
                continue
            hosted_url = f"{message_url}/{quote(message['id'], safe='')}/hostedContents"
            for item in self.collection(self.graph, hosted_url):
                response = self.graph.get(f"{hosted_url}/{quote(item['id'], safe='')}/$value", timeout=60)
                response.raise_for_status()
                if details := image_details(response.content):
                    return {**details, "messageId": message["id"]}
        raise ValueError("No decodable Teams image was delivered by the agent during this turn.")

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

    def trace_phases(self) -> dict[str, dict[str, int]]:
        from autopilot_monitoring import Destination, LOGS, project_resource_id

        if self._destination is None:
            self._destination = Destination.from_project(self.arm, project_resource_id(self.env))
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            return self._destination.traces(logs, run_id=self.run_id, since=self.started_at)

    def monitor(self) -> dict[str, int]:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            phases = self.trace_phases()
            completed = {marker: values["completed"] for marker, values in phases.items() if "completed" in values}
            if self.completed_markers <= set(completed):
                return {marker: completed[marker] for marker in sorted(self.completed_markers)}
            time.sleep(self.poll)
        raise TimeoutError("Application Insights did not return every completed Teams test marker.")

    def fault_signals(self, marker: str) -> dict[str, int]:
        from autopilot_monitoring import LOGS

        if self._destination is None:
            raise ValueError("Application Insights destination is not resolved.")
        with self.auth.get_session(f"{LOGS}/.default") as logs:
            return self._destination.fault_signals(logs, marker=marker, since=self.started_at)

    def probe(self, evidence: dict) -> None:
        marker = self.run_id + "-probe"
        expected = f"PROBE OK {marker}"
        self.trace_phases()
        url = f"{GRAPH}/chats/{quote(self.chat, safe='')}/messages"
        evidence.update(marker=marker, stage="graph-post-not-verified")
        response = self.graph.post(url, json={"body": {"contentType": "text",
            "content": f"テスト識別子: {marker}\nツールは呼ばず、次の一行だけ返してください。\n{expected}"},
        }, timeout=60)
        evidence["graphPostStatus"] = response.status_code
        require(response.status_code == 201, f"Graph did not accept the test message: HTTP {response.status_code}.")
        sent = response.json()
        self.last_sent = {"id": "probe", "marker": marker, "messageId": sent["id"]}
        sent_at = graph_time(sent["createdDateTime"])
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            phases = self.trace_phases().get(marker, {})
            evidence["tracePhases"] = phases
            if not evidence.get("replyId"):
                for message in self.collection(self.graph, url, params={"$top": 30}):
                    sender = ((message.get("from") or {}).get("user") or {}).get("id")
                    if (sender == self.agent and message.get("createdDateTime")
                            and graph_time(message["createdDateTime"]) >= sent_at
                            and plain((message.get("body") or {}).get("content", "")) == expected):
                        evidence["replyId"] = message["id"]
                        break
            result = diagnosis(True, bool(evidence.get("replyId")), phases)
            evidence["stage"] = result
            if result == "verified":
                return
            if result in {"turn-processing-failed", "reply-submission-failed"}:
                break
            time.sleep(self.poll)
        raise ValueError(f"Teams diagnostic probe did not verify: {evidence.get('stage', 'no-correlated-runtime-evidence')}.")

    def meeting(self, marker: str) -> None:
        owner = self.env["AGENT_OWNER_UPN"]
        create_marker = marker + "-create"
        created = {
            "id": "meeting-create", "tools": ["Calendar"],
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
            "id": "meeting-cancel", "tools": ["Calendar"],
            "prompt": f"受入テスト会議 {self.run_id}-meeting-create を実際に取り消してください。"
                      "取り消しを承認します。他の予定は変更しません。回答に {marker} を含めてください。",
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
        # Invoke the real Logic App trigger, not a direct Foundry invocation under the developer's identity.
        time.sleep(150)
        name = self.env.get("SCHEDULE_LOGIC_APP_NAME") or f"{self.env['AGENT_NAME']}-schedule"
        workflow = (f"{ARM}/subscriptions/{self.env['AZURE_SUBSCRIPTION_ID']}/resourceGroups/"
                    f"{self.env['AZURE_RESOURCE_GROUP']}/providers/Microsoft.Logic/workflows/{name}")
        started = datetime.now(timezone.utc)
        self.request(self.arm, "POST", f"{workflow}/triggers/Every_tick/run?api-version=2016-06-01")
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            runs = self.collection(self.arm, f"{workflow}/runs?api-version=2016-06-01&$top=10")
            if any(run.get("properties", {}).get("status") == "Succeeded"
                   and graph_time(run["properties"]["startTime"]) >= started for run in runs):
                turn = self.wait_turn(marker, "schedule")
                assert_case({"id": "schedule-run", "tools": ["web_search|websearch"], "links": True},
                            turn, self.prefix, marker)
                self.wait_reply(turn, sent_at)
                return
            time.sleep(self.poll)
        raise TimeoutError("No successful Logic App run and correlated schedule result.")

    def routine(self) -> None:
        title = self.run_id + "-routine"
        inspected = self.case({
            "id": "routine-list", "tools": ["list_schedules"],
            "prompt": f"あなたの定期実行ツールで私の登録一覧を確認し、名前が正確に {title} のものだけ報告してください。"
                      "名前と繰り返し頻度を記載し、印 {marker} を添えてください。変更しません。",
        })
        turn = self.wait_turn(inspected["marker"])
        listed = plain(turn[f"{self.prefix}_response"])
        saved = title in listed and bool(re.search(r"毎日|daily", listed, re.I))
        self.case({
            "id": "routine-delete", "tools": ["delete_schedule"],
            "prompt": f"タイトルが正確に {title} のテスト用ルーティン1件だけを取り消してください。"
                      "これは取り消しの承認です。該当するものがなければ何も消さないでください。"
                      "回答に識別子 {marker} を含めてください。",
        })
        confirmed = self.case({
            "id": "routine-verify", "tools": ["list_schedules"],
            "prompt": f"定期実行ツールで一覧を確認し、タイトルが正確に {title} のものが無ければ "
                      "REMOVED、残っていれば STILL PRESENT と回答してください。識別子 {marker} を含め、他の予定は出力しません。",
        })
        turn = self.wait_turn(confirmed["marker"])
        removed = plain(turn[f"{self.prefix}_response"])
        require(saved, "The new routine was not listed with a daily recurrence.")
        require("REMOVED" in removed and "STILL PRESENT" not in removed,
                "The exact test routine was not removed; inspect the marked schedule.")

    def case(self, case: dict) -> dict:
        marker = self.run_id + "-" + case["id"]
        prompt = case["prompt"].replace("{marker}", marker)
        if case["id"] in {"internal-mail", "owner-chat"}:
            recipient = self.env["AGENT_OWNER_UPN"]
            domain = recipient.rpartition("@")[2].casefold()
            internal_domains = {value.strip().casefold() for value in self.env.get("ORGANIZATION_INTERNAL_DOMAINS", "").split(",")}
            require(bool(domain) and domain in internal_domains, "The test recipient is not a verified internal owner.")
            prompt = prompt.replace("{owner}", recipient)
        if case["id"] == "internal-mail":
            prompt = prompt.replace("{mailCanary}", self.mail_canary)
        elif case["id"] == "mail-retrieve":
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
            # The runtime correlates the first marker; follow-up prompts can name an older test item.
            prompt = f"テスト識別子: {marker}\n{prompt}"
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
        assert_case(case, turn, self.prefix, marker)
        reply = self.wait_reply(turn, sent["createdDateTime"])
        self.last_sent.update(replyId=reply["id"], hubTurn=turn[f"{self.prefix}_name"])
        self.completed_markers.add(marker)
        if case["id"] == "dataverse":
            require(plain(self.teammate_name) in plain(turn[f"{self.prefix}_response"]),
                    "The answer does not match the name read independently from Dataverse.")
        elif case["id"] == "mail-retrieve":
            require(self.mail_canary in plain(turn[f"{self.prefix}_response"]),
                    "The reply does not contain the value read from the exact test email.")
        delivered_document = self.document(marker, sent["createdDateTime"], reply) if case.get("document") else None
        delivered_image = self.image(sent["createdDateTime"], reply) if case.get("image") else None
        if case.get("schedule"):
            self.schedule(marker, sent["createdDateTime"])
        result = {**self.last_sent, "status": "passed"}
        if delivered_image:
            result["image"] = delivered_image
        if delivered_document:
            result["document"] = delivered_document
        if case["id"] == "internal-mail":
            mail = self.received_mail(marker, sent["createdDateTime"])
            result["receivedMailId"] = mail["id"]
            if self.use_work_iq:
                version = self.work_iq_mail(marker, mail["internetMessageId"])
                result["workIq"] = {"tool": "fetch", "toolboxVersion": version}
        elif case["id"] == "owner-chat":
            posted = self.wait_agent_message(sent["createdDateTime"], f"通知 {marker}", exclude_id=reply["id"])
            result["postedMessageId"] = posted["id"]
        elif case["id"] == "skill-recommendation":
            skill = self.wait_skill("meeting-follow-up")
            result["hubSkillId"] = skill[f"{self.prefix}_skillid"]
        print(f"PASS: {case['id']} (reply and Hub turn match).", flush=True)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--env", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--case", choices=sorted(REQUIRED_CASES),
                        help="Run one stage; only a run without --case is full acceptance.")
    parser.add_argument("--diagnose", action="store_true",
                        help="Probe a configured hired Autopilot and its logs without Hub or a full suite.")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    target = args.target.resolve()
    if args.diagnose and args.case:
        parser.error("--diagnose cannot be combined with --case")
    report = {"status": "unmeasured", "scope": "diagnostic" if args.diagnose else args.case or "full", "results": []}
    test = None
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from run_first_stage import approval, skill_root

        root = skill_root(target)
        sys.path.insert(0, str(root / "scripts"))
        from scaffold_ai_teammate import load_dotenv

        env = load_dotenv(args.env or target / ".env")
        require(args.timeout > 0, "--timeout must be positive.")
        if args.diagnose:
            if not args.execute:
                print("Plan: verify the configured developer and hired identity, send one synthetic Teams turn, "
                      "then correlate its exact reply with Application Insights. No writes in plan mode.")
                return 0
            for key in ("AGENTIC_USER_ID", "AGENT_INSTANCE_APP_ID", "AGENT_OWNER_ID", "AZURE_SUBSCRIPTION_ID",
                        "AZURE_RESOURCE_GROUP", "AZURE_AI_ACCOUNT", "AZURE_AI_PROJECT"):
                require(bool(env.get(key)), f"Missing {key}")
            os.environ.update(env)
            sys.path.insert(0, str(root.parent / "standard" / "scripts"))
            test = Acceptance(env, importlib.import_module("auth_helper"), args.timeout, diagnostic=True)
            report["runId"] = test.run_id
            evidence = {"stage": "preflight"}
            report["probe"] = evidence
            test.connect(require_hub=False)
            test.probe(evidence)
            report["status"] = "probe-passed"
            print("PASS: verified the hired Teams reply and its correlated Application Insights trace.")
            return 0
        cases = json.loads((target / "regression" / "first-stage.json").read_text(encoding="utf-8"))["cases"]
        require({case["id"] for case in cases} == REQUIRED_CASES and len(cases) == len(REQUIRED_CASES),
                "First-stage suite must contain every mandatory acceptance case, exactly once.")
        require(all(not case.get("enabledBy") for case in cases if case["id"] != "image"),
                "Mandatory acceptance cases cannot be disabled.")
        if args.case == "mail-retrieve":
            cases = [case for case in cases if case["id"] in {"internal-mail", args.case}]
        elif args.case:
            cases = [case for case in cases if case["id"] == args.case]
        if not args.execute:
            print(json.dumps(cases, ensure_ascii=False, indent=2))
            return 0
        evidence = approval(target)
        require(evidence["hiredUserId"] == env.get("AGENTIC_USER_ID"), "Approval belongs to another agent user.")
        for key in ("AGENT_DISPLAY_NAME", "AGENTIC_USER_ID", "AGENT_INSTANCE_APP_ID", "AGENT_OWNER_ID", "AGENT_OWNER_UPN", "AGENT_UPN", "DATAVERSE_URL",
                    "PUBLISHER_PREFIX", "EVAL_AGENT_KEY", "AZURE_SUBSCRIPTION_ID", "AZURE_RESOURCE_GROUP", "AGENT_NAME"):
            require(bool(env.get(key)), f"Missing {key}")
        require(bool(re.fullmatch(r"[a-z][a-z0-9_]*", env["PUBLISHER_PREFIX"])), "Invalid publisher prefix.")
        require(env.get("IMAGE_GENERATION_ENABLED", "").lower() in {"true", "false"},
                "IMAGE_GENERATION_ENABLED must record the user's explicit answer.")
        require(env.get("WORK_IQ_ACCEPTANCE", "false").strip().lower() in {"true", "false"},
                "WORK_IQ_ACCEPTANCE must be true or false.")
        os.environ.update(env)
        sys.path.insert(0, str(root.parent / "standard" / "scripts"))
        auth = importlib.import_module("auth_helper")
        test = Acceptance(env, auth, args.timeout)
        report["runId"] = test.run_id
        test.connect(require_skills=not args.case or args.case in {"skills-document", "skill-recommendation"})
        for case in cases:
            if case.get("enabledBy") and env.get(case["enabledBy"], "").lower() != "true":
                require(not args.case, f"{args.case} is disabled by the user's decision.")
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
        if args.case:
            if test.completed_markers:
                report["results"].append({"id": "app-insights", "status": "passed", "traces": test.monitor()})
            report["status"] = "case-passed"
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
    except (OSError, ValueError, KeyError, RuntimeError, RequestException, ClientAuthenticationError) as exc:
        if isinstance(exc, RequestException):
            report["error"] = (f"HTTP {exc.response.status_code}"
                               if exc.response is not None else "Cloud request failed before an HTTP response.")
        elif isinstance(exc, ClientAuthenticationError):
            report["error"] = "The selected authentication profile needs valid delegated consent or renewal."
        else:
            report["error"] = str(exc)
        if test is not None and test.last_sent:
            report["lastSent"] = test.last_sent
            try:
                marker = test.last_sent["marker"]
                report["failureTracePhases"] = test.trace_phases().get(marker, {})
                if report["failureTracePhases"]:
                    report["failureSignals"] = test.fault_signals(marker)
            except (KeyError, ValueError, RuntimeError, RequestException, ClientAuthenticationError) as log_error:
                report["failureTraceError"] = type(log_error).__name__
        print(f"NOT COMPLETE: {report['error']}", file=sys.stderr)
        return 2
    finally:
        if args.execute:
            directory = target / "regression"
            destination = (directory / "first-stage-diagnostic.json" if args.diagnose else
                           directory / "first-stage-cases" / f"{args.case}.json" if args.case else
                           directory / "first-stage-results.json")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
