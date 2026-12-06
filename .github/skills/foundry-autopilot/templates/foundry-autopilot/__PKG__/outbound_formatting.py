"""Normalize Markdown before it is sent through Teams or the scheduled route."""

from __future__ import annotations

import re
import unicodedata

_BOLD = re.compile(r"(?<!\*)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\*)")
_FENCE_MARKER = re.compile(r"(`{3,}|~{3,})(.*)$")
_LIST_TOKEN = re.compile(r"(?:[-+*]|\d{1,9}[.)])")
_REFERENCE_START = re.compile(r"^\[(?:\\.|[^\]\\])+\]:(.*)$")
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


def _visual_columns(text: str) -> int:
    columns = 0
    for char in text:
        if char == "\t":
            columns += 4 - (columns % 4)
        else:
            columns += 1
    return columns


def _container_line(line: str) -> tuple[str, int, int, int | None]:
    text = line.rstrip("\r\n")
    position = 0
    quote_depth = 0
    list_content_indent: int | None = None
    quote_base = 0
    while True:
        whitespace = position
        while whitespace < len(text) and text[whitespace] in " \t":
            whitespace += 1
        relative_indent = _visual_columns(text[quote_base:whitespace])
        if list_content_indent is None and relative_indent >= 4:
            break
        if whitespace < len(text) and text[whitespace] == ">":
            quote_depth += 1
            position = whitespace + 1
            if position < len(text) and text[position] in " \t":
                position += 1
            quote_base = position
            continue
        token = _LIST_TOKEN.match(text, whitespace)
        if token is not None:
            whitespace_end = token.end()
            while (
                whitespace_end < len(text)
                and text[whitespace_end] in " \t"
            ):
                whitespace_end += 1
            padding = text[token.end():whitespace_end]
            if not padding:
                break
            padding_columns = _visual_columns(
                text[token.start():token.end()]
                + padding
            ) - _visual_columns(text[token.start():token.end()])
            if padding_columns <= 4:
                position = whitespace_end
            else:
                position = token.end()
                target = _visual_columns(text[token.start():token.end()]) + 1
                while (
                    position < whitespace_end
                    and _visual_columns(text[token.start():position + 1])
                    <= target
                ):
                    position += 1
            list_content_indent = (
                _visual_columns(text[quote_base:position])
            )
            continue
        break
    indentation = position
    while indentation < len(text) and text[indentation] in " \t":
        indentation += 1
    return (
        text[indentation:],
        quote_depth,
        _visual_columns(text[position:indentation]),
        list_content_indent,
    )


def _leading_list_marker_column(line: str) -> int | None:
    text = line.rstrip("\r\n")
    position = 0
    quote_base = 0
    while True:
        whitespace = position
        while whitespace < len(text) and text[whitespace] in " \t":
            whitespace += 1
        if _visual_columns(text[quote_base:whitespace]) >= 4:
            return None
        if whitespace < len(text) and text[whitespace] == ">":
            position = whitespace + 1
            if position < len(text) and text[position] in " \t":
                position += 1
            quote_base = position
            continue
        if _LIST_TOKEN.match(text, whitespace):
            return _visual_columns(text[quote_base:whitespace])
        return None


def _fence_parts(
    line: str,
    *,
    active_list_quote_depth: int | None = None,
    active_list_indent: int | None = None,
) -> tuple[str, str, int, int | None] | None:
    content, quote_depth, indent, list_indent = _container_line(line)
    if (
        list_indent is None
        and active_list_indent is not None
        and quote_depth == active_list_quote_depth
        and indent >= active_list_indent
    ):
        list_indent = active_list_indent
    if quote_depth == 0 and list_indent is None and indent > 3:
        return None
    match = _FENCE_MARKER.fullmatch(content)
    if match is None:
        return None
    marker, suffix = match.groups()
    if marker[0] == "`" and "`" in suffix:
        return None
    return marker, suffix, quote_depth, list_indent


def _is_reference_destination_line(text: str) -> bool:
    value = text.strip()
    if not value or value.startswith(("```", "~~~")):
        return False
    destination = r"(?:<[^>\r\n]+>|(?:\\.|[^\s])+)"
    title = r'(?:[ \t]+(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\((?:\\.|[^)\\])*\)))?'
    return re.fullmatch(destination + title + r"[ \t]*", value) is not None


def _closes_fence(
    line: str,
    *,
    fence_character: str,
    fence_length: int,
    quote_depth: int,
    list_content_indent: int | None,
) -> bool:
    content, current_quote_depth, indent, list_indent = _container_line(line)
    if current_quote_depth != quote_depth or list_indent is not None:
        return False
    marker = re.fullmatch(r"(`{3,}|~{3,})[ \t]*", content)
    if marker is None:
        return False
    value = marker.group(1)
    if value[0] != fence_character or len(value) < fence_length:
        return False
    if list_content_indent is None:
        return indent <= 3
    return list_content_indent <= indent <= list_content_indent + 3


def _is_indented_code(line: str) -> bool:
    content, _quote_depth, indent, list_indent = _container_line(line)
    return bool(content) and list_indent is None and indent >= 4


def _is_indented_code_in_context(
    line: str,
    *,
    list_quote_depth: int | None,
    list_content_indent: int | None,
) -> bool:
    content, quote_depth, indent, line_list_indent = _container_line(line)
    if not content:
        return False
    if line_list_indent is not None:
        return indent >= 4
    if (
        list_content_indent is not None
        and list_quote_depth == quote_depth
    ):
        return indent >= list_content_indent + 4
    return indent >= 4


def _title_delimiter(text: str) -> str | None:
    opener = re.search(r"(?:^|[ \t])([\"'(])", text)
    if opener is None:
        return None
    opening = opener.group(1)
    closing = ")" if opening == "(" else opening
    escaped = False
    for char in text[opener.end():]:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == closing:
            return None
    return closing


def _has_title_opener(text: str) -> bool:
    return re.search(r"(?:^|[ \t])([\"'(])", text) is not None


def _is_reference_title(text: str) -> bool:
    value = text.strip()
    if len(value) < 2:
        return False
    if value[0] not in "\"'(":
        return False
    if _title_delimiter(value) is not None:
        return True
    if value[0] == "(":
        return value.endswith(")")
    return value.endswith(value[0])


def _closes_title(text: str, delimiter: str) -> bool:
    escaped = False
    for char in text:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == delimiter:
            return True
    return False


def _reference_definition(line: str) -> tuple[bool, bool, str | None] | None:
    content, _quote_depth, _indent, _list_indent = _container_line(line)
    match = _REFERENCE_START.match(content)
    if match is None:
        return None
    remainder = match.group(1)
    if not remainder.strip():
        return True, True, None
    delimiter = _title_delimiter(remainder)
    return False, not _has_title_opener(remainder), delimiter


def _reference_label(text: str) -> str:
    return " ".join(text.split()).casefold()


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


def _defined_reference_labels(text: str) -> set[str]:
    labels: set[str] = set()
    in_fence = False
    in_indented_code = False
    fence_character = ""
    fence_length = 0
    fence_quote_depth = 0
    fence_list_indent: int | None = None
    fence_list_marker_column: int | None = None
    list_quote_depth: int | None = None
    list_content_indent: int | None = None
    list_marker_column: int | None = None
    list_item_empty = False
    for line in text.splitlines():
        if in_fence:
            _content, quote_depth, indent, line_list_indent = (
                _container_line(line)
            )
            if fence_list_indent is not None and not line.strip():
                continue
            sibling_column = _leading_list_marker_column(line)
            exited = (
                quote_depth < fence_quote_depth
                or (
                    fence_list_indent is not None
                    and (
                        (
                            line_list_indent is not None
                            and sibling_column is not None
                            and fence_list_marker_column is not None
                            and sibling_column <= fence_list_marker_column
                        )
                        or (
                            line_list_indent is None
                            and indent < fence_list_indent
                        )
                    )
                )
            )
            if not exited:
                if _closes_fence(
                    line,
                    fence_character=fence_character,
                    fence_length=fence_length,
                    quote_depth=fence_quote_depth,
                    list_content_indent=fence_list_indent,
                ):
                    in_fence = False
                continue
            in_fence = False
        content, _quote_depth, _indent, _list_indent = _container_line(
            line
        )
        if _list_indent is not None:
            list_quote_depth = _quote_depth
            list_content_indent = _list_indent
            list_marker_column = _leading_list_marker_column(line)
            list_item_empty = not content.strip()
        elif list_content_indent is not None and (
            (list_item_empty and not line.strip())
            or _quote_depth != list_quote_depth
            or (_indent < list_content_indent and line.strip())
        ):
            list_quote_depth = None
            list_content_indent = None
            list_marker_column = None
            list_item_empty = False
        if in_indented_code:
            if not line.strip():
                continue
            if _is_indented_code_in_context(
                line,
                list_quote_depth=list_quote_depth,
                list_content_indent=list_content_indent,
            ):
                continue
            in_indented_code = False
        if _is_indented_code_in_context(
            line,
            list_quote_depth=list_quote_depth,
            list_content_indent=list_content_indent,
        ):
            in_indented_code = True
            continue
        match = _REFERENCE_START.match(content)
        if match is not None:
            end = _bracket_end(content, 0)
            if end >= 0:
                labels.add(_reference_label(content[1:end - 1]))
        fence = _fence_parts(
            line,
            active_list_quote_depth=list_quote_depth,
            active_list_indent=list_content_indent,
        )
        if fence is not None:
            (
                marker,
                _suffix,
                fence_quote_depth,
                fence_list_indent,
            ) = fence
            in_fence = True
            fence_character = marker[0]
            fence_length = len(marker)
            fence_list_marker_column = (
                _leading_list_marker_column(line)
                if _leading_list_marker_column(line) is not None
                else list_marker_column
            )
    return labels


def _reference_usage_end(
    text: str, start: int, reference_labels: set[str]
) -> int:
    if text[start] != "[" or not reference_labels:
        return -1
    end = _bracket_end(text, start)
    if end < 0:
        return -1
    label = _reference_label(text[start + 1:end - 1])
    following = end
    if following < len(text) and text[following] == "(":
        return -1
    if following < len(text) and text[following] == "[":
        second_end = _bracket_end(text, following)
        if (
            second_end >= 0
            and following + 1 == second_end - 1
            and label in reference_labels
        ):
            return end
        return -1
    if label not in reference_labels:
        return -1
    return end


def _normalize_chunk(
    chunk: str, reference_labels: set[str]
) -> str:
    output: list[str] = []
    plain: list[str] = []

    def flush() -> None:
        if plain:
            output.append(_normalize_bold("".join(plain)))
            plain.clear()

    index = 0
    while index < len(chunk):
        char = chunk[index]
        reference_end = _reference_usage_end(
            chunk, index, reference_labels
        )
        if reference_end >= 0:
            flush()
            output.append(chunk[index:reference_end])
            index = reference_end
            continue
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
    fence_quote_depth = 0
    fence_list_indent: int | None = None
    fence_list_marker_column: int | None = None
    list_quote_depth: int | None = None
    list_content_indent: int | None = None
    list_marker_column: int | None = None
    list_item_empty = False
    reference_waiting_target = False
    reference_maybe_title = False
    reference_title_delimiter: str | None = None
    reference_quote_depth = 0
    reference_list_indent: int | None = None

    def flush_normal() -> None:
        if normal:
            output.append(_normalize_chunk(
                "".join(normal), reference_labels
            ))
            normal.clear()

    reference_labels = _defined_reference_labels(text)
    for line in text.splitlines(keepends=True):
        if reference_title_delimiter is not None:
            if not line.strip():
                reference_title_delimiter = None
            else:
                output.append(line)
            if _closes_title(line, reference_title_delimiter):
                reference_title_delimiter = None
            if reference_title_delimiter is not None or line.strip():
                continue
        if reference_waiting_target:
            if not line.strip():
                reference_waiting_target = False
                reference_maybe_title = False
            content, _quote_depth, _indent, _list_indent = _container_line(line)
            if content.strip() and _is_reference_destination_line(content):
                output.append(line)
                reference_waiting_target = False
                reference_title_delimiter = _title_delimiter(content)
                reference_maybe_title = not _has_title_opener(content)
                continue
            reference_waiting_target = False
        if reference_maybe_title:
            content, _quote_depth, _indent, _list_indent = _container_line(line)
            if _is_reference_title(content):
                output.append(line)
                reference_title_delimiter = _title_delimiter(content)
                reference_maybe_title = False
                continue
            reference_maybe_title = False
        if in_fence:
            _content, quote_depth, indent, line_list_indent = (
                _container_line(line)
            )
            if fence_list_indent is not None and not line.strip():
                output.append(line)
                continue
            sibling_column = _leading_list_marker_column(line)
            if (
                quote_depth < fence_quote_depth
                or (
                    fence_list_indent is not None
                    and (
                        (
                            line_list_indent is not None
                            and line_list_indent <= fence_list_indent
                        )
                        or (
                            line_list_indent is None
                            and indent < fence_list_indent
                        )
                        or (
                            sibling_column is not None
                            and fence_list_marker_column is not None
                            and sibling_column <= fence_list_marker_column
                        )
                    )
                )
            ):
                in_fence = False
                fence_character = ""
                fence_length = 0
                fence_quote_depth = 0
                fence_list_indent = None
                fence_list_marker_column = None
            if in_fence:
                output.append(line)
                if _closes_fence(
                    line,
                    fence_character=fence_character,
                    fence_length=fence_length,
                    quote_depth=fence_quote_depth,
                    list_content_indent=fence_list_indent,
                ):
                    in_fence = False
                    fence_character = ""
                    fence_length = 0
                    fence_quote_depth = 0
                    fence_list_indent = None
                    fence_list_marker_column = None
                continue
        content, quote_depth, indent, line_list_indent = _container_line(
            line
        )
        if line_list_indent is not None:
            list_quote_depth = quote_depth
            list_content_indent = line_list_indent
            list_marker_column = _leading_list_marker_column(line)
            list_item_empty = not content.strip()
        elif list_content_indent is not None and (
            (list_item_empty and not line.strip())
            or quote_depth != list_quote_depth
            or (indent < list_content_indent and line.strip())
        ):
            list_quote_depth = None
            list_content_indent = None
            list_marker_column = None
            list_item_empty = False
        if in_indented_code:
            if not line.strip() and "\n" in line:
                output.append(line)
                continue
            if _is_indented_code_in_context(
                line,
                list_quote_depth=list_quote_depth,
                list_content_indent=list_content_indent,
            ):
                output.append(line)
                continue
            in_indented_code = False
        if _is_indented_code_in_context(
            line,
            list_quote_depth=list_quote_depth,
            list_content_indent=list_content_indent,
        ):
            flush_normal()
            in_indented_code = True
            output.append(line)
            continue
        reference = _reference_definition(line)
        if reference is not None:
            flush_normal()
            output.append(line)
            (
                _content,
                reference_quote_depth,
                _indent,
                reference_list_indent,
            ) = _container_line(line)
            (
                reference_waiting_target,
                reference_maybe_title,
                reference_title_delimiter,
            ) = reference
            continue
        match = _fence_parts(
            line,
            active_list_quote_depth=list_quote_depth,
            active_list_indent=list_content_indent,
        )
        if match is not None:
            flush_normal()
            marker, _suffix, fence_quote_depth, fence_list_indent = match
            direct_marker_column = _leading_list_marker_column(line)
            fence_list_marker_column = (
                direct_marker_column
                if direct_marker_column is not None
                else list_marker_column
            )
            in_fence = True
            fence_character = marker[0]
            fence_length = len(marker)
            output.append(line)
            continue
        normal.append(line)
    flush_normal()
    return "".join(output)
