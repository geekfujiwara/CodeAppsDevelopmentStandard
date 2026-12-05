"""Normalize Markdown before it is sent through Teams or the scheduled route."""

from __future__ import annotations

import re
import unicodedata

_BOLD = re.compile(r"(?<!\*)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\*)")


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


def normalize_teams_markdown(text: str) -> str:
    """Add the outer spaces Teams needs around bold text in Japanese sentences."""
    in_fence = False
    fence_marker = ""
    output: list[str] = []
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        marker = stripped[:3]
        if marker in {"```", "~~~"}:
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            output.append(line)
            continue
        if in_fence:
            output.append(line)
            continue
        parts = line.split("`")
        for index in range(0, len(parts), 2):
            parts[index] = _normalize_bold(parts[index])
        output.append("`".join(parts))
    return "".join(output)
