"""Format Teams replies and outbound chat bodies."""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_right
from html import escape
from typing import Any

from markdown_it import MarkdownIt

_BOLD_SOURCE = re.compile(
    r"(?<![\\*])\*\*(?=\S)([\s\S]+?)(?<=\S)(?<!\\)\*\*(?!\*)"
)
_URL = re.compile(
    r"(?:https?://|mailto:)[^\s<>`\"']+",
    re.IGNORECASE,
)
_MARKDOWN = MarkdownIt("commonmark")
_CHAT_MESSAGES = re.compile(r"/(?:me/)?chats/[^/?#]+/messages", re.IGNORECASE)
_TEAMS_DEEP_LINK_MD = re.compile(
    r"\[([^\[\]\r\n]+)\]\(\s*(https://teams\.microsoft\.com/l/(?:message|chat)/([^/?#\s)]+)[^\s)]*)\s*\)",
    re.IGNORECASE,
)
_TEAMS_DEEP_LINK_RAW = re.compile(
    r"https://teams\.microsoft\.com/l/(?:message|chat)/([^/?#\s<>\"')]+)[^\s<>\"')]*",
    re.IGNORECASE,
)
_ONE_ON_ONE_CHAT = re.compile(
    r"^19:([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})_([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})@unq\.gbl\.spaces$",
    re.IGNORECASE,
)


def _requester_can_access_chat(
    encoded_chat_id: str,
    *,
    requester_id: str = "",
    current_chat_id: str = "",
    accessible_chat_ids: set[str] | None = None,
) -> bool:
    from urllib.parse import unquote

    conv_id = unquote(encoded_chat_id).strip()
    allowed = {c.casefold() for c in (accessible_chat_ids or set()) if c}
    if current_chat_id:
        allowed.add(current_chat_id.casefold())
    if conv_id.casefold() in allowed:
        return True
    match = _ONE_ON_ONE_CHAT.fullmatch(conv_id)
    if match:
        if not requester_id:
            return False
        return requester_id.casefold() in {match.group(1).casefold(), match.group(2).casefold()}
    # Group or channel chat: allow only when explicitly confirmed accessible to the requester
    return False


def strip_inaccessible_teams_links(
    text: str,
    *,
    requester_id: str = "",
    current_chat_id: str = "",
    accessible_chat_ids: set[str] | None = None,
) -> str:
    """Remove Teams chat/message URLs when the requester is not a participant in that chat."""
    if "teams.microsoft.com/l/" not in text.casefold():
        return text

    def _replace_md(match: re.Match[str]) -> str:
        label, _url, conv_part = match.group(1), match.group(2), match.group(3)
        if _requester_can_access_chat(
            conv_part,
            requester_id=requester_id,
            current_chat_id=current_chat_id,
            accessible_chat_ids=accessible_chat_ids,
        ):
            return match.group(0)
        return label

    cleaned = _TEAMS_DEEP_LINK_MD.sub(_replace_md, text)

    def _replace_raw(match: re.Match[str]) -> str:
        if _requester_can_access_chat(
            match.group(1),
            requester_id=requester_id,
            current_chat_id=current_chat_id,
            accessible_chat_ids=accessible_chat_ids,
        ):
            return match.group(0)
        return ""

    return _TEAMS_DEEP_LINK_RAW.sub(_replace_raw, cleaned)


def teams_text_body(text: str, *, link: tuple[str, str] | None = None) -> dict[str, str]:
    if link is not None:
        label, url = link
        paragraphs = "".join(f"<p>{escape(part)}</p>" for part in text.split("\n\n"))
        return {"contentType": "html", "content": paragraphs + f'<p><a href="{escape(url)}">{escape(label)}</a></p>'}
    if "\n" not in text and "\r" not in text:
        return {"contentType": "text", "content": text}
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return {"contentType": "html", "content": "<br>".join(escape(line) for line in lines)}


def format_work_iq_chat_post(tool_name: str, args: Any) -> dict[str, Any] | None:
    name = re.sub(r"[-_]+", "_", tool_name.casefold()).removeprefix("mcp_")
    if name != "workiq_create_entity" or not isinstance(args, dict):
        return None
    path = args.get("parentUrl")
    if not isinstance(path, str) or not _CHAT_MESSAGES.fullmatch(path):
        return None
    raw = args.get("jsonBody")
    if isinstance(raw, str):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError("Teams 投稿の jsonBody が有効な JSON ではありません。") from error
    elif isinstance(raw, dict):
        payload = raw
    else:
        raise ValueError("Teams 投稿の jsonBody は JSON オブジェクトまたは JSON 文字列で指定してください。")
    body = payload.get("body") if isinstance(payload, dict) else None
    if not isinstance(body, dict) or not isinstance(body.get("content"), str):
        raise ValueError("Teams 投稿の body.content は文字列で指定してください。")
    content_type = body.get("contentType")
    if not isinstance(content_type, str) or content_type.casefold() not in {"text", "html"}:
        raise ValueError("Teams 投稿の body.contentType は text または html で指定してください。")
    formatted = teams_text_body(body["content"]) if content_type.casefold() == "text" else None
    if formatted and formatted["contentType"] == "html":
        payload = {**payload, "body": {**body, **formatted}}
    elif isinstance(raw, str):
        return None
    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError("Teams 投稿の jsonBody を JSON 文字列に変換できません。") from error
    return {**args, "jsonBody": encoded}


def _needs_separator(character: str) -> bool:
    if not character or character.isspace():
        return False
    return unicodedata.category(character)[0] in {"L", "N"}


def _normalize_bold(
    segment: str,
    source_start: int,
    strong_ranges: set[tuple[int, int]],
    source: str,
) -> str:
    source_end = source_start + len(segment)
    insertions: set[int] = set()
    for start, end in strong_ranges:
        if source_start <= start <= source_end:
            if start and _needs_separator(source[start - 1]):
                insertions.add(start - source_start)
        if source_start <= end <= source_end:
            if end < len(source) and _needs_separator(source[end]):
                insertions.add(end - source_start)
    if not insertions:
        return segment
    output: list[str] = []
    for index, character in enumerate(segment):
        if index in insertions:
            output.append(" ")
        output.append(character)
    if len(segment) in insertions:
        output.append(" ")
    return "".join(output)


def _strong_open_count(text: str) -> int:
    return sum(
        child.type == "strong_open"
        for token in _MARKDOWN.parse(text, {})
        for child in token.children or []
    )


def _strong_ranges(text: str) -> set[tuple[int, int]]:
    expected = _strong_open_count(text)
    if expected == 0 or "**" not in text:
        return set()
    ranges: set[tuple[int, int]] = set()
    for match in _BOLD_SOURCE.finditer(text):
        neutralized = (
            text[:match.start()]
            + "~~"
            + match.group(1)
            + "~~"
            + text[match.end():]
        )
        if _strong_open_count(neutralized) < expected:
            ranges.add(match.span())
    return ranges


def _bracket_end(text: str, start: int) -> int:
    escaped = False
    for index in range(start + 1, len(text)):
        char = text[index]
        if char in "\r\n":
            return -1
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "]":
            return index + 1
    return -1


def _link_destination_end(text: str, start: int) -> int:
    depth = 1
    escaped = False
    in_angle = False
    cursor = start
    while cursor < len(text):
        char = text[cursor]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "<":
            in_angle = True
        elif char == ">" and in_angle:
            in_angle = False
        elif not in_angle and char == "(":
            depth += 1
        elif not in_angle and char == ")":
            depth -= 1
            if depth == 0:
                return cursor + 1
        cursor += 1
    return -1


def _reference_label(text: str) -> str:
    return " ".join(text.split()).casefold()


def _bracket_end_multiline(text: str, start: int) -> int:
    escaped = False
    for index in range(start + 1, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "]":
            return index + 1
    return -1


def _reference_usage_lines(
    text: str, reference_labels: set[str]
) -> set[int]:
    protected: set[int] = set()
    line_starts = [0]
    line_starts.extend(
        index + 1
        for index, char in enumerate(text)
        if char == "\n"
    )

    def lines_between(start: int, end: int) -> range:
        first = bisect_right(line_starts, start) - 1
        last = bisect_right(line_starts, end - 1) - 1
        return range(first, last + 1)

    def protect_multiline(start: int, end: int) -> None:
        lines = lines_between(start, end)
        if len(lines) > 1:
            protected.update(lines)

    index = 0
    while index < len(text):
        start = text.find("[", index)
        if start < 0:
            break
        end = _bracket_end_multiline(text, start)
        if end < 0:
            index = start + 1
            continue
        label = _reference_label(text[start + 1:end - 1])
        if end < len(text) and text[end] == "(":
            index = end
            continue
        if end < len(text) and text[end] == "[":
            second_end = _bracket_end_multiline(text, end)
            if second_end >= 0:
                second_label = _reference_label(text[end + 1:second_end - 1])
                if not second_label:
                    if label in reference_labels:
                        protect_multiline(start, end)
                elif second_label in reference_labels:
                    protect_multiline(end, second_end)
                index = second_end
                continue
        elif label in reference_labels:
            protect_multiline(start, end)
        index = end
    return protected


def _reference_usage_end(
    text: str, start: int, reference_labels: set[str]
) -> int:
    if text[start] != "[" or not reference_labels:
        return -1
    end = _bracket_end(text, start)
    if end < 0:
        return -1
    label = _reference_label(text[start + 1:end - 1])
    if end < len(text) and text[end] == "(":
        return -1
    if end < len(text) and text[end] == "[":
        second_end = _bracket_end(text, end)
        if (
            second_end >= 0
            and end + 1 == second_end - 1
            and label in reference_labels
        ):
            return end
        return -1
    return end if label in reference_labels else -1


def _protected_lines(
    text: str,
) -> tuple[set[int], set[int], set[int], set[str]]:
    environment: dict = {}
    tokens = _MARKDOWN.parse(text, environment)
    protected: set[int] = set()
    inline_code: set[int] = set()
    multiline_inline_code: set[int] = set()
    for token in tokens:
        if token.map and (
            token.type in {"fence", "code_block", "html_block"}
        ):
            protected.update(range(token.map[0], token.map[1]))
        elif (
            token.map
            and token.type == "inline"
            and token.map[1] - token.map[0] > 1
            and any(
                child.type == "code_inline"
                for child in token.children or []
            )
        ):
            inline_code.update(range(token.map[0], token.map[1]))
            multiline_inline_code.update(range(token.map[0], token.map[1]))
        if (
            token.map
            and token.type == "inline"
            and any(
                child.type == "code_inline"
                for child in token.children or []
            )
        ):
            inline_code.update(range(token.map[0], token.map[1]))
        if (
            token.map
            and token.type == "inline"
            and token.map[1] - token.map[0] > 1
            and any(
                child.type == "link_open"
                for child in token.children or []
            )
        ):
            protected.update(range(token.map[0], token.map[1]))
    references = environment.get("references") or {}
    duplicate_references = environment.get("duplicate_refs") or []
    labels = {
        _reference_label(str(label))
        for label in references
    }
    labels.update(
        _reference_label(str(reference.get("label")))
        for reference in duplicate_references
        if reference.get("label")
    )
    for reference in [
        *references.values(),
        *duplicate_references,
    ]:
        source_map = reference.get("map")
        if (
            isinstance(source_map, list)
            and len(source_map) == 2
            and all(isinstance(value, int) for value in source_map)
        ):
            protected.update(range(source_map[0], source_map[1]))
    protected.update(_reference_usage_lines(text, labels))
    return (
        protected,
        inline_code,
        multiline_inline_code,
        labels,
    )


def _matching_backticks(
    text: str, start: int, count: int
) -> int:
    marker = "`" * count
    cursor = start
    while True:
        found = text.find(marker, cursor)
        if found < 0:
            return -1
        before = text[found - 1] if found else ""
        after = text[found + count] if found + count < len(text) else ""
        if before != "`" and after != "`":
            return found
        cursor = found + 1


def _html_tag_end(text: str, start: int) -> int:
    quote = ""
    escaped = False
    for index in range(start + 1, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
        elif char == ">":
            return index + 1
    return -1


def _normalize_line(
    line: str,
    line_start: int,
    source: str,
    reference_labels: set[str],
    allow_inline_code: bool,
    strong_ranges: set[tuple[int, int]],
    code_span_ticks: int | None,
    allow_multiline_inline_code: bool,
) -> tuple[str, int | None]:
    output: list[str] = []
    plain: list[str] = []

    def flush() -> None:
        if plain:
            value = "".join(plain)
            output.append(
                _normalize_bold(
                    value,
                    line_start + index - len(value),
                    strong_ranges,
                    source,
                )
            )
            plain.clear()

    index = 0
    while index < len(line):
        if code_span_ticks is not None:
            close = _matching_backticks(
                line, index, code_span_ticks
            )
            if close < 0:
                flush()
                output.append(line[index:])
                return "".join(output), code_span_ticks
            flush()
            output.append(line[index:close + code_span_ticks])
            index = close + code_span_ticks
            code_span_ticks = None
            continue
        if line[index] == "`" and allow_inline_code:
            slash_count = 0
            cursor = index - 1
            while cursor >= 0 and line[cursor] == "\\":
                slash_count += 1
                cursor -= 1
            if slash_count % 2:
                plain.append(line[index])
                index += 1
                continue
            count = 1
            while (
                index + count < len(line)
                and line[index + count] == "`"
            ):
                count += 1
            close = _matching_backticks(
                line, index + count, count
            )
            flush()
            if close < 0:
                if allow_multiline_inline_code:
                    flush()
                    output.append(line[index:])
                    return "".join(output), count
                plain.extend(line[index:index + count])
                index += count
                continue
            output.append(line[index:close + count])
            index = close + count
            continue
        if line[index] == "<":
            tag_end = _html_tag_end(line, index)
            if tag_end >= 0:
                flush()
                output.append(line[index:tag_end])
                index = tag_end
                continue
        reference_end = _reference_usage_end(
            line, index, reference_labels
        )
        if reference_end >= 0:
            flush()
            output.append(line[index:reference_end])
            index = reference_end
            continue
        if line.startswith("](", index):
            link_end = _link_destination_end(line, index + 2)
            if link_end >= 0:
                flush()
                output.append(line[index:link_end])
                index = link_end
                continue
        url = _URL.match(line, index)
        if url is not None:
            flush()
            output.append(url.group(0))
            index = url.end()
            continue
        plain.append(line[index])
        index += 1
    flush()
    return "".join(output), code_span_ticks


def normalize_teams_markdown(text: str) -> str:
    """Add outer spaces around bold text only in plain Markdown lines."""
    (
        protected,
        inline_code,
        multiline_inline_code,
        reference_labels,
    ) = _protected_lines(text)
    strong_ranges = _strong_ranges(text)
    lines = text.splitlines(keepends=True)
    output: list[str] = []
    code_span_ticks: int | None = None
    line_start = 0
    for index, line in enumerate(lines):
        if index in protected:
            output.append(line)
            line_start += len(line)
            continue
        rendered, code_span_ticks = _normalize_line(
            line,
            line_start,
            text,
            reference_labels,
            index in inline_code,
            strong_ranges,
            code_span_ticks,
            index in multiline_inline_code,
        )
        output.append(rendered)
        line_start += len(line)
    return "".join(output)
