"""Normalize Markdown before it is sent through Teams or the scheduled route."""

from __future__ import annotations

import re
import unicodedata

_BOLD = re.compile(r"(?<!\*)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\*)")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})(.*?)(?:\r?\n)?$")
_REFERENCE_TARGET = re.compile(r"^([ \t]*\[[^\]]+\]:[ \t]+)(\S+)")
_URL = re.compile(r"(?:https?://|mailto:)[^\s<>`\"']+")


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
    for index in range(start, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return -1


def _normalize_line(line: str) -> str:
    reference = _REFERENCE_TARGET.match(line)
    reference_prefix = ""
    body = line
    if reference is not None:
        reference_prefix = reference.group(1)
        body = line[len(reference_prefix):]
    output: list[str] = [reference_prefix]
    plain: list[str] = []

    def flush() -> None:
        if plain:
            output.append(_normalize_bold("".join(plain)))
            plain.clear()

    index = 0
    while index < len(body):
        char = body[index]
        if char == "`":
            count = 1
            while index + count < len(body) and body[index + count] == "`":
                count += 1
            close = _matching_backticks(body, index, count)
            if close >= 0:
                flush()
                output.append(body[index:close + count])
                index = close + count
                continue
        if body.startswith("](", index):
            close = _link_destination_end(body, index + 2)
            if close >= 0:
                plain.extend("](")
                flush()
                output.append(body[index + 2:close])
                index = close
                continue
        url = _URL.match(body, index)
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
    in_fence = False
    fence_character = ""
    fence_length = 0
    output: list[str] = []
    for line in text.splitlines(keepends=True):
        match = _FENCE.match(line)
        if in_fence:
            output.append(line)
            if match is not None:
                marker = match.group(1)
                suffix = match.group(2).strip()
                if (
                    marker[0] == fence_character
                    and len(marker) >= fence_length
                    and not suffix
                ):
                    in_fence = False
                    fence_character = ""
                    fence_length = 0
            continue
        if match is not None:
            marker = match.group(1)
            in_fence = True
            fence_character = marker[0]
            fence_length = len(marker)
            output.append(line)
            continue
        output.append(_normalize_line(line))
    return "".join(output)
