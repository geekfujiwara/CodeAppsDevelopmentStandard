"""Normalize Markdown before it is sent through Teams or the scheduled route."""

from __future__ import annotations

import re
import unicodedata

_BOLD = re.compile(r"(?<!\*)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\*)")
_FENCE = re.compile(
    r"^[ \t>]*(?:(?:[-+*]|\d+[.)])[ \t]+)?"
    r"(`{3,}|~{3,})(.*?)(?:\r?\n)?$"
)
_CLOSING_FENCE = re.compile(
    r"^[ \t>]*(`{3,}|~{3,})[ \t]*(?:\r?\n)?$"
)
_INDENTED_CODE = re.compile(
    r"^(?:[ \t]*>[ \t]?)*(?: {4}|\t)"
)
_REFERENCE_LINE = re.compile(
    r"^[ \t]*\[[^\]]+\]:[ \t]*"
    r"(?:"
    r"\r?\n[ \t]*\S[^\r\n]*(?:\r?\n|$)"
    r"|[^\r\n]+(?:\r?\n|$)"
    r")"
    r"(?:[ \t]+[^\r\n]*(?:\r?\n|$))*",
    re.MULTILINE,
)
_URL = re.compile(
    r"(?:https?://|mailto:)[^\s<>`\"']+",
    re.IGNORECASE,
)


def _needs_separator(character: str) -> bool:
    if not character or character.isspace():
        return False
    return unicodedata.category(character)[0] in {"L", "N"}


def _normalize_bold(segment: str) -> str:
    if "**" not in segment:
        return segment
    parts: list[str] = []
    cursor = 0
    for match in _BOLD.finditer(segment):
        parts.append(segment[cursor:match.start()])
        before = segment[match.start() - 1] if match.start() else ""
        after = segment[match.end()] if match.end() < len(segment) else ""
        if _needs_separator(before):
            parts.append(" ")
        parts.append(match.group(0))
        if _needs_separator(after):
            parts.append(" ")
        cursor = match.end()
    parts.append(segment[cursor:])
    return "".join(parts)


def _matching_backticks(text: str, start: int, count: int) -> int:
    marker = "`" * count
    cursor = start + count
    while True:
        found = text.find(marker, cursor)
        if found < 0:
            return -1
        before = text[found - 1] if found else ""
        after = text[found + count] if found + count < len(text) else ""
        if before != "`" and after != "`":
            return found
        cursor = found + 1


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


def _normalize_chunk(chunk: str) -> str:
    output: list[str] = []
    plain: list[str] = []

    def flush() -> None:
        if plain:
            output.append(_normalize_bold("".join(plain)))
            plain.clear()

    index = 0
    while index < len(chunk):
        if index == 0 or chunk[index - 1] == "\n":
            reference = _REFERENCE_LINE.match(chunk, index)
            if reference is not None:
                flush()
                output.append(reference.group(0))
                index = reference.end()
                continue
        char = chunk[index]
        if char == "`":
            count = 1
            while index + count < len(chunk) and chunk[index + count] == "`":
                count += 1
            close = _matching_backticks(chunk, index, count)
            if close >= 0:
                flush()
                output.append(chunk[index:close + count])
                index = close + count
                continue
        if chunk.startswith("](", index):
            close = _link_destination_end(chunk, index + 2)
            if close >= 0:
                flush()
                output.append(chunk[index:close])
                index = close
                continue
        url = _URL.match(chunk, index)
        if url is not None:
            flush()
            output.append(url.group(0))
            index = url.end()
            continue
        plain.append(char)
        index += 1
    flush()
    return "".join(output)


def normalize_teams_markdown(text: str) -> str:
    """Add outer spaces around bold text without rewriting protected Markdown."""
    output: list[str] = []
    normal: list[str] = []
    in_fence = False
    in_indented_code = False
    fence_character = ""
    fence_length = 0

    def flush_normal() -> None:
        if normal:
            output.append(_normalize_chunk("".join(normal)))
            normal.clear()

    for line in text.splitlines(keepends=True):
        if in_fence:
            output.append(line)
            closing = _CLOSING_FENCE.match(line)
            if closing is not None:
                marker = closing.group(1)
                if (
                    marker[0] == fence_character
                    and len(marker) >= fence_length
                ):
                    in_fence = False
                    fence_character = ""
                    fence_length = 0
            continue
        if in_indented_code:
            if not line.strip() and "\n" in line:
                output.append(line)
                continue
            if _INDENTED_CODE.match(line):
                output.append(line)
                continue
            in_indented_code = False
        if _INDENTED_CODE.match(line):
            flush_normal()
            in_indented_code = True
            output.append(line)
            continue
        match = _FENCE.match(line)
        if match is not None:
            flush_normal()
            marker = match.group(1)
            in_fence = True
            fence_character = marker[0]
            fence_length = len(marker)
            output.append(line)
            continue
        normal.append(line)
    flush_normal()
    return "".join(output)
