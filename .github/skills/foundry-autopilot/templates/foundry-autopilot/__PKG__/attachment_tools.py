"""Read conversation attachments locally and hand them over to internal colleagues."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import zipfile
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import quote
from xml.etree import ElementTree

import httpx
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel, Field

from .calendar_writes import CalendarWriteBlocked
from .conversation_assets import ConversationAssets
from .file_delivery import (
    FILES_READ_WRITE,
    MAX_BYTES,
    UPLOAD_ROOT,
    create_read_link,
    grant_users_read,
    save_file,
)
from .meeting_graph import MeetingGraph
from .outbound_formatting import teams_text_body
from .teams_notice import GRAPH_BASE, Requester, verify_private_agent_chat
from .work_iq_tools import (
    WORK_IQ_SCOPE,
    WorkIQFailure,
    directory_people,
    graph_directory_pages,
    people_search_path,
    search_internal_people,
)

logger = logging.getLogger(__name__)

READ_TOOL = "read_attached_file"
SEND_COLLEAGUE_TOOL = "send_colleague_teams_message"
MAX_EXTRACT_CHARS = 40_000
MAX_ZIP_MEMBER_BYTES = 25 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 80 * 1024 * 1024

TokenProvider = Callable[[str], Awaitable[Optional[str]]]


class ReadAttachedFileParams(BaseModel):
    path: str = Field(
        min_length=1,
        max_length=500,
        description="Local path (from the incoming attachment note) or filename of the attached file.",
    )
    offset: int = Field(default=0, ge=0, description="Character offset for reading long documents in chunks.")
    max_chars: int = Field(default=20_000, ge=500, le=MAX_EXTRACT_CHARS)


class SendColleagueMessageParams(BaseModel):
    recipient: str = Field(
        min_length=1,
        max_length=120,
        pattern=r'^[^"\r\n\\]+$',
        description=(
            "The colleague's name, name fragment, or internal email as given in the user's request "
            "or a uniquely approved prior proposal. Keep that lookup phrase even if an earlier "
            "directory search found a longer display name. This tool verifies the recipient."
        ),
    )
    message: str = Field(
        min_length=1,
        max_length=8_000,
        description=(
            "Friendly, well-formatted business message in Japanese/user language with appropriate "
            "emojis and blank lines between paragraphs."
        ),
    )
    attachment_paths: list[str] = Field(
        default_factory=list,
        max_length=5,
        description=(
            "Optional paths or filenames of files the requester attached in this conversation "
            "to share with the recipient."
        ),
    )


def _attachment_roots(assets: ConversationAssets | None = None) -> list[Path]:
    candidates = [
        Path(os.path.expanduser("~")) / "incoming",
        Path(os.path.expanduser("~")) / "conversation-assets",
    ]
    if assets is not None:
        candidates.append(assets.root)
    resolved: list[Path] = []
    for root in candidates:
        try:
            r = root.resolve()
        except OSError:
            continue
        if r not in resolved:
            resolved.append(r)
    return resolved


def resolve_requester_attachment(
    raw_path: str,
    *,
    current_files: list[Path] | None = None,
    assets: ConversationAssets | None = None,
) -> Path | None:
    """Resolve only real files inside incoming/conversation-assets, never arbitrary host files."""
    clean = raw_path.strip()
    if not clean:
        return None
    roots = _attachment_roots(assets)
    incoming_root = (Path(os.path.expanduser("~")) / "incoming").resolve()

    def _allowed(candidate: Path) -> bool:
        try:
            if candidate.is_symlink() or not candidate.is_file():
                return False
            real = candidate.resolve()
        except OSError:
            return False
        if not any(real == root or root in real.parents for root in roots):
            return False
        if real == incoming_root or incoming_root in real.parents:
            return True
        if current_files and any(real == f.resolve() for f in current_files if f.exists()):
            return True
        if assets is not None:
            for rec in reversed(assets.records):
                if rec.get("actor") == "requester" and rec.get("path"):
                    try:
                        if Path(str(rec["path"])).resolve() == real:
                            return True
                    except OSError:
                        continue
        return False

    direct = Path(clean).expanduser()
    if _allowed(direct):
        return direct.resolve()

    target_name = Path(clean).name.casefold()
    if current_files:
        for f in reversed(current_files):
            if f.name.casefold() == target_name and _allowed(f):
                return f.resolve()
    if assets is not None:
        for rec in reversed(assets.records):
            if rec.get("actor") != "requester" or not rec.get("path"):
                continue
            cand = Path(str(rec["path"]))
            if (cand.name.casefold() == target_name or str(rec.get("name") or "").casefold() == target_name) and _allowed(cand):
                return cand.resolve()
    if incoming_root.is_dir():
        matches = sorted(
            (p for p in incoming_root.rglob("*") if p.name.casefold() == target_name and _allowed(p)),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if matches:
            return matches[0]
    return None


def _safe_zip_members(data: bytes) -> zipfile.ZipFile:
    archive = zipfile.ZipFile(io.BytesIO(data))
    total = 0
    for info in archive.infolist():
        if info.flag_bits & 0x1 or info.file_size > MAX_ZIP_MEMBER_BYTES:
            archive.close()
            raise ValueError("Archive member is encrypted or exceeds safe size limits.")
        total += info.file_size
        if total > MAX_ZIP_TOTAL_BYTES:
            archive.close()
            raise ValueError("Archive uncompressed size exceeds safe limits.")
    return archive


def _extract_svg_summary(text: str) -> str:
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return ""
    attrs = {k: root.attrib[k] for k in ("width", "height", "viewBox") if k in root.attrib}
    labels: list[str] = []
    for elem in root.iter():
        local = elem.tag.rsplit("}", 1)[-1].lower()
        if local in {"title", "desc", "text", "tspan"} and elem.text and elem.text.strip():
            val = " ".join(elem.text.split())
            if val and val not in labels:
                labels.append(val)
                if len(labels) >= 120:
                    break
    header = [f"[SVG Summary] root attributes={attrs or 'none'}"]
    if labels:
        header.append("[SVG Text Labels] " + " | ".join(labels))
    return "\n".join(header) + "\n\n"


def _extract_docx(data: bytes) -> str:
    with _safe_zip_members(data) as archive:
        xml_bytes = archive.read("word/document.xml")
    root = ElementTree.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    lines: list[str] = []
    for para in root.findall(".//w:p", ns):
        parts = [node.text for node in para.findall(".//w:t", ns) if node.text]
        if parts:
            lines.append("".join(parts))
    return "\n".join(lines)


def _extract_xlsx(data: bytes) -> str:
    with _safe_zip_members(data) as archive:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            s_root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            for si in s_root.findall(".//{*}si"):
                shared.append("".join(t.text or "" for t in si.findall(".//{*}t")))
        sheets = sorted(n for n in archive.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        out: list[str] = []
        for sheet in sheets[:10]:
            out.append(f"=== {Path(sheet).stem} ===")
            w_root = ElementTree.fromstring(archive.read(sheet))
            for row in w_root.findall(".//{*}row")[:300]:
                vals: list[str] = []
                for cell in row.findall("{*}c"):
                    kind = cell.attrib.get("t", "")
                    v_node = cell.find("{*}v")
                    raw = v_node.text if v_node is not None and v_node.text else ""
                    if kind == "s" and raw.isdigit() and int(raw) < len(shared):
                        vals.append(shared[int(raw)])
                    elif kind == "inlineStr":
                        vals.append("".join(t.text or "" for t in cell.findall(".//{*}t")))
                    elif raw:
                        vals.append(raw)
                if vals:
                    out.append("\t".join(vals))
        return "\n".join(out)


def _extract_pptx(data: bytes) -> str:
    from pptx import Presentation

    deck = Presentation(io.BytesIO(data))
    out: list[str] = []
    for idx, slide in enumerate(deck.slides, 1):
        out.append(f"=== Slide {idx} ===")
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                txt = shape.text_frame.text.strip()
                if txt:
                    out.append(txt)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                out.append(f"[Notes] {notes}")
    return "\n".join(out)


def extract_file_text(path: Path) -> str:
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        raise ValueError(f"{path.name} exceeds {MAX_BYTES:,} bytes.")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _extract_docx(data)
    if suffix == ".xlsx":
        return _extract_xlsx(data)
    if suffix == ".pptx":
        return _extract_pptx(data)
    for encoding in ("utf-8-sig", "utf-8", "cp932"):
        try:
            decoded = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f"{path.name} is a binary file ({len(data):,} bytes) that cannot be decoded as text.")
    if suffix == ".svg" or "<svg" in decoded[:500].lower():
        return _extract_svg_summary(decoded) + decoded
    return decoded


def _pick_single_colleague(people: list[dict[str, Any]], query: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    needle = query.strip().casefold()
    exact = [
        p for p in people
        if any(str(p.get(field) or "").strip().casefold() == needle for field in ("displayName", "userPrincipalName", "mail"))
    ]
    if len(exact) == 1:
        return exact[0], []
    if len(exact) > 1:
        return None, exact
    if len(people) == 1:
        return people[0], []
    return None, people


def build_attachment_and_colleague_tools(
    *,
    activity: Any,
    graph_token: TokenProvider,
    requester: Requester | None,
    agent_id: str,
    tenant_id: str,
    current_files: list[Path] | None = None,
    assets: ConversationAssets | None = None,
) -> list[Tool]:
    tools: list[Tool] = []

    async def read_handler(params: ReadAttachedFileParams, _invocation: Any) -> str | ToolResult:
        target = resolve_requester_attachment(params.path, current_files=current_files, assets=assets)
        if target is None:
            return ToolResult(
                text_result_for_llm="The specified attachment was not found in this conversation's incoming files.",
                result_type="failure",
                error="attachment-not-found",
            )
        try:
            full_text = extract_file_text(target)
        except (OSError, ValueError, zipfile.BadZipFile, ElementTree.ParseError) as error:
            logger.warning("Could not read attached file %s: %s", target.name, error)
            return ToolResult(
                text_result_for_llm=f"Could not extract text from {target.name}: {error}",
                result_type="failure",
                error="attachment-unreadable",
            )
        total = len(full_text)
        chunk = full_text[params.offset : params.offset + params.max_chars]
        end = params.offset + len(chunk)
        more = f" (showing chars {params.offset}..{end} of {total}; call again with offset={end} for more)" if end < total else f" (complete, {total} chars)"
        return f"File: {target.name}{more}\n\n{chunk}"

    tools.append(define_tool(
        READ_TOOL,
        description=(
            "Read the text, Markdown (.md), SVG (.svg diagram labels + XML), CSV, JSON, Word (.docx), "
            "Excel (.xlsx), or PowerPoint (.pptx) content of a file attached by the user in this "
            "conversation. Always use this tool instead of code_interpreter to read incoming attachments."
        ),
        handler=read_handler,
        params_type=ReadAttachedFileParams,
        skip_permission=True,
    ))

    chat_id = getattr(getattr(activity, "conversation", None), "id", "") or ""
    if requester is None or not chat_id or not agent_id or not tenant_id:
        return tools

    async def send_handler(params: SendColleagueMessageParams, _invocation: Any) -> str | ToolResult:
        resolved_files: list[Path] = []
        for raw in params.attachment_paths:
            found = resolve_requester_attachment(raw, current_files=current_files, assets=assets)
            if found is None:
                return ToolResult(
                    text_result_for_llm=f"Attachment '{raw}' was not found among files uploaded by this requester.",
                    result_type="failure",
                    error="attachment-not-found",
                )
            if found not in resolved_files:
                resolved_files.append(found)

        g_token = await graph_token("https://graph.microsoft.com/.default")
        w_token = await graph_token(WORK_IQ_SCOPE)
        if not g_token:
            return ToolResult(
                text_result_for_llm="The agent's delegated token is unavailable right now.",
                result_type="failure",
                error="token-unavailable",
            )

        try:
            async with httpx.AsyncClient(timeout=90, follow_redirects=False) as client:
                await verify_private_agent_chat(client, g_token, chat_id, requester.id, agent_id)

                # 1. Resolve colleague via Work IQ (fallback to Graph only on 405/501)
                people: list[dict[str, Any]] = []
                if w_token:
                    try:
                        people = await search_internal_people(w_token, agent_id, params.recipient, 10,
                                                              require_complete=True)
                    except WorkIQFailure as err:
                        if err.code not in {"people-workiq-unsupported", "reports-workiq-unsupported"}:
                            raise
                        rows = await graph_directory_pages(client, g_token, people_search_path(params.recipient, 10))
                        people = directory_people({"value": rows}, strict=True)
                else:
                    raise ValueError("Work IQ token is required to resolve internal colleagues.")

                target_person, candidates = _pick_single_colleague(people, params.recipient)
                if target_person is None:
                    names = ", ".join(f"{c['displayName']} ({c.get('userPrincipalName') or c.get('mail')})" for c in candidates[:5])
                    outcome = "recipient-ambiguous" if candidates else "recipient-not-found"
                    logger.info("Colleague send blocked: %s", outcome)
                    return ToolResult(
                        text_result_for_llm=(
                            f"Multiple colleagues matched '{params.recipient}': {names}. Ask which person they mean."
                            if candidates else
                            f"No active colleague matched '{params.recipient}'. Ask for their name or work email."
                        ),
                        result_type="failure", error=outcome,
                    )

                recipient_id = str(target_person["id"])
                recipient_name = str(target_person.get("displayName") or params.recipient)
                if recipient_id.casefold() == agent_id.casefold():
                    return ToolResult(
                        text_result_for_llm="Cannot send a colleague message to the agent itself.",
                        result_type="failure",
                        error="invalid-recipient",
                    )

                # 2. If attachments are included, upload to the agent's OneDrive and bind specific-people read access
                #    strictly to {requester.id, recipient_id}.
                shared_links: list[tuple[str, str]] = []
                if resolved_files:
                    od_token = await graph_token(FILES_READ_WRITE)
                    if not od_token:
                        raise ValueError("OneDrive token unavailable for attachment handover.")
                    od_headers = {"Authorization": f"Bearer {od_token}"}
                    folder = f"{UPLOAD_ROOT}/handover/{datetime.now():%Y-%m-%d}"
                    allowed_viewers = {requester.id, recipient_id}
                    for fpath in resolved_files:
                        data = fpath.read_bytes()
                        if len(data) > MAX_BYTES:
                            raise ValueError(f"{fpath.name} exceeds {MAX_BYTES:,} bytes.")
                        remote_path = quote(f"{folder}/{fpath.name}", safe="/")
                        item = await save_file(client, od_headers, remote_path, data)
                        raw_link = await create_read_link(client, od_headers, item["id"], "users")
                        bound_link = await grant_users_read(
                            client, od_headers, item["id"], raw_link, allowed_viewers, strict=True,
                        )
                        shared_links.append((fpath.name, bound_link))

                # 3. Search existing agent <-> recipient 1:1 Teams chat first; create only if absent
                work_iq = MeetingGraph(client, agent_id, tenant_id, w_token)

                async def _write_teams(path: str, payload: dict[str, Any]) -> dict[str, Any]:
                    return await work_iq.work_iq_entity("create_entity", "parentUrl", path, payload, 201)

                dm_id = ""
                existing_chats = await client.get(
                    f"{GRAPH_BASE}/me/chats",
                    headers={"Authorization": f"Bearer {g_token}"},
                    params={"$filter": "chatType eq 'oneOnOne'", "$expand": "members", "$top": 50},
                )
                if existing_chats.status_code == 200:
                    wanted_pair = {agent_id.casefold(), recipient_id.casefold()}
                    for ch in (existing_chats.json().get("value") or []):
                        m_ids = {str(m.get("userId") or "").casefold() for m in (ch.get("members") or [])}
                        if ch.get("chatType") == "oneOnOne" and m_ids == wanted_pair and ch.get("id"):
                            dm_id = str(ch["id"])
                            break
                if not dm_id:
                    dm = await _write_teams("/chats", {
                        "chatType": "oneOnOne",
                        "members": [
                            {
                                "@odata.type": "#microsoft.graph.aadUserConversationMember",
                                "roles": ["owner"],
                                "user@odata.bind": f"{GRAPH_BASE}/users('{uid}')",
                            }
                            for uid in (agent_id, recipient_id)
                        ],
                    })
                    dm_id = str(dm.get("id") or "")
                await verify_private_agent_chat(client, g_token, dm_id, recipient_id, agent_id)

                formatted = teams_text_body(params.message)
                if shared_links:
                    html_main = (
                        formatted["content"]
                        if formatted["contentType"] == "html"
                        else escape(params.message)
                    )
                    items_html = "<br>".join(
                        f'・<a href="{escape(url, quote=True)}">{escape(fname)}</a>'
                        for fname, url in shared_links
                    )
                    body_payload = {
                        "contentType": "html",
                        "content": f"{html_main}<br><br>📎 <strong>共有ファイル（閲覧権限付与済み）</strong><br>{items_html}",
                    }
                else:
                    body_payload = formatted

                posted = await _write_teams(f"/chats/{quote(dm_id, safe='')}/messages", {"body": body_payload})
                sender_id = (((posted.get("from") or {}).get("user") or {}).get("id") or "")
                if not posted.get("id") or sender_id.casefold() != agent_id.casefold():
                    raise ValueError("Teams did not confirm posting as the hired agent.")

                files_note = (
                    f" Attached viewer-restricted OneDrive links for: {', '.join(n for n, _ in shared_links)}."
                    if shared_links else ""
                )
                return (
                    f"Successfully sent the message to {recipient_name} in the agent's 1:1 Teams chat "
                    f"(messageId={posted['id']}).{files_note} "
                    f"IMPORTANT: Because {requester.name} is not a member of the 1:1 chat with "
                    f"{recipient_name}, do NOT include any Teams chat/message URL in your reply."
                )
        except (httpx.HTTPError, CalendarWriteBlocked, WorkIQFailure, ValueError, OSError) as error:
            logger.warning("send_colleague_teams_message failed: %s", error)
            return ToolResult(
                text_result_for_llm=f"Could not complete sending to {params.recipient}: {error}. Do not claim it was sent.",
                result_type="failure",
                error="colleague-message-failed",
            )

    tools.append(define_tool(
        SEND_COLLEAGUE_TOOL,
        description=(
            "Find or create the agent's 1:1 Teams chat with an internal colleague and send a friendly, "
            "emoji-rich, well-spaced message (optionally handing over files attached in this "
            "conversation as recipient-authorized OneDrive links). Use for messages or replies to an "
            "individual colleague, including one-way instructions to complete a task by a deadline. "
            "Preserve the requested action and deadline without adding commitments or an unrequested reply. "
            "Use the supplied lookup name, not a guessed recipient. Not for group chats or channels."
        ),
        handler=send_handler,
        params_type=SendColleagueMessageParams,
        skip_permission=True,
    ))
    return tools
