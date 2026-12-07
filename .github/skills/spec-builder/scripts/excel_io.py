"""Deterministic workbook extraction for spec-builder."""

from __future__ import annotations

import json
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zipfile import BadZipFile


class WorkbookExtractionError(RuntimeError):
    """Raised when an xlsx workbook cannot be extracted safely."""


def _color_signature(color: Any) -> str:
    if color is None:
        return ""
    if color.type == "rgb" and color.rgb:
        return color.rgb
    if color.type == "theme":
        tint = f":{color.tint}" if color.tint else ""
        return f"theme:{color.theme}{tint}"
    if color.type == "indexed":
        return f"indexed:{color.indexed}"
    return ""


def _display_value(value: Any) -> str:
    if value.__class__.__module__ == "openpyxl.worksheet.formula":
        fields = {
            name: field
            for name, field in vars(value).items()
            if field is not None
        }
        return (
            f"{value.__class__.__name__}:"
            f"{json.dumps(fields, ensure_ascii=False, sort_keys=True)}"
        )
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _markdown_text(value: str) -> str:
    return value.replace("|", r"\|").replace("\n", "<br>")


def extract_workbook_markdown(source_path: Path) -> str:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:
        raise WorkbookExtractionError(
            "openpyxl が見つかりません。spec-builder/scripts/requirements.txt を "
            "インストールしてください。"
        ) from exc

    try:
        workbook = load_workbook(source_path, data_only=False, read_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, OSError, KeyError, TypeError, ValueError) as exc:
        raise WorkbookExtractionError(
            f"xlsx を安全に読み取れませんでした: {source_path.name}"
        ) from exc

    try:
        lines = [
            f"# Excel 抽出: `{source_path.name}`",
            "",
            f"- シート数: {len(workbook.sheetnames)}",
            "- 抽出方式: openpyxl（数式文字列と表示順を保持）",
            "- 証跡: 各行の Evidence は `シート名!セル座標` です",
            "- 空セルと結合セルの後続セルは省略しています",
            "",
        ]

        for sheet in workbook.worksheets:
            lines.extend(
                [
                    f"## シート: `{sheet.title}`",
                    "",
                    f"- 使用範囲: `{sheet.calculate_dimension()}`",
                    f"- 結合セル: {len(sheet.merged_cells.ranges)}",
                    "",
                    "| Evidence | 値 | 塗りつぶし | 数式 |",
                    "| --- | --- | --- | --- |",
                ]
            )

            row_count = 0
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.value is None:
                        continue
                    value = _display_value(cell.value)
                    if not value:
                        continue
                    fill = _color_signature(cell.fill.fgColor)
                    lines.append(
                        "| "
                        f"`{sheet.title}!{cell.coordinate}` | "
                        f"{_markdown_text(value)} | "
                        f"`{fill}` | "
                        f"{'yes' if cell.data_type == 'f' else ''} |"
                    )
                    row_count += 1

            if row_count == 0:
                lines.append("| _（値なし）_ |  |  |  |")
            lines.append("")

        return "\n".join(lines).rstrip() + "\n"
    finally:
        workbook.close()
