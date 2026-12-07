"""Permissively licensed, local document extraction for spec-builder."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable


class DocumentExtractionError(RuntimeError):
    """Raised when a local document converter cannot produce trustworthy staging."""


@dataclass(frozen=True)
class ExtractionResult:
    markdown: str
    processor: str


def _markdown_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("|", r"\|").replace("\n", "<br>")


def _markdown_table(rows: Iterable[Iterable[Any]]) -> str:
    normalized = [[_markdown_cell(cell) for cell in row] for row in rows]
    normalized = [row for row in normalized if row]
    if not normalized:
        return ""
    width = max(len(row) for row in normalized)
    normalized = [row + [""] * (width - len(row)) for row in normalized]
    header = normalized[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in normalized[1:])
    return "\n".join(lines)


def _extract_docx(source_path: Path, *, ocr_language: str, ocr_embedded: bool) -> ExtractionResult:
    try:
        from docx import Document
        from docx.document import Document as DocumentType
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise DocumentExtractionError(
            "python-docx が見つかりません。spec-builder/scripts/requirements.txt "
            "をインストールしてください。"
        ) from exc

    try:
        document: DocumentType = Document(source_path)
    except Exception as exc:
        raise DocumentExtractionError(
            f"docx を安全に読み取れませんでした: {source_path.name}"
        ) from exc

    lines = [
        f"# Word 抽出: `{source_path.name}`",
        "",
        "- 抽出方式: python-docx（ローカル処理）",
        "- Evidence: `DOCX!paragraph-N` / `DOCX!table-N`",
        "",
    ]
    paragraph_number = 0
    table_number = 0
    found_content = False

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            paragraph_number += 1
            text = Paragraph(child, document).text.strip()
            if not text:
                continue
            found_content = True
            lines.extend(
                [
                    f"## Evidence: `DOCX!paragraph-{paragraph_number}`",
                    "",
                    text,
                    "",
                ]
            )
        elif isinstance(child, CT_Tbl):
            table_number += 1
            table = Table(child, document)
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            rendered = _markdown_table(rows)
            if not rendered:
                continue
            found_content = True
            lines.extend(
                [
                    f"## Evidence: `DOCX!table-{table_number}`",
                    "",
                    rendered,
                    "",
                ]
            )

    image_parts = [
        part
        for part in document.part.related_parts.values()
        if getattr(part, "content_type", "").startswith("image/")
    ]
    if image_parts:
        if not ocr_embedded:
            raise DocumentExtractionError(
                f"{source_path.name} には埋め込み画像が {len(image_parts)} 件あります。"
                " Tesseract OCR を実行する場合は --ocr-embedded-images を指定してください。"
            )
        lines.extend(
            _ocr_relationship_images(
                image_parts,
                prefix="DOCX",
                ocr_language=ocr_language,
            )
        )
        found_content = True

    if not found_content:
        raise DocumentExtractionError(f"docx から抽出可能な内容がありません: {source_path.name}")
    return ExtractionResult("\n".join(lines).rstrip() + "\n", "python-docx")


def _shape_text(shape: Any) -> list[str]:
    values: list[str] = []
    if getattr(shape, "has_text_frame", False):
        text = "\n".join(
            paragraph.text.strip()
            for paragraph in shape.text_frame.paragraphs
            if paragraph.text.strip()
        ).strip()
        if text:
            values.append(text)
    return values


def _chart_rows(chart: Any) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for plot_number, plot in enumerate(chart.plots, start=1):
        series = list(plot.series)
        if not series:
            continue
        try:
            categories = [str(category) for category in plot.categories]
        except (AttributeError, TypeError, ValueError):
            categories = []
        if not categories:
            first_x_value = getattr(series[0]._element, "xVal", None)
            if first_x_value is not None:
                categories = [
                    first_x_value.pt_v(index)
                    for index in range(first_x_value.ptCount_val)
                ]
        series_values = [list(item.values) for item in series]
        row_count = max(len(categories), *(len(values) for values in series_values))
        if row_count == 0:
            continue
        rows.append([f"Plot {plot_number} Category", *(item.name for item in series)])
        for index in range(row_count):
            rows.append(
                [
                    categories[index] if index < len(categories) else f"Item {index + 1}",
                    *(
                        values[index] if index < len(values) else ""
                        for values in series_values
                    ),
                ]
            )
    return rows


def _extract_pptx(source_path: Path, *, ocr_language: str, ocr_embedded: bool) -> ExtractionResult:
    try:
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
    except ImportError as exc:
        raise DocumentExtractionError(
            "python-pptx が見つかりません。spec-builder/scripts/requirements.txt "
            "をインストールしてください。"
        ) from exc

    try:
        presentation = Presentation(source_path)
    except Exception as exc:
        raise DocumentExtractionError(
            f"pptx を安全に読み取れませんでした: {source_path.name}"
        ) from exc

    lines = [
        f"# PowerPoint 抽出: `{source_path.name}`",
        "",
        "- 抽出方式: python-pptx（ローカル処理）",
        "- Evidence: `PPTX!slide-N!shape-M` / `PPTX!slide-N!notes`",
        "",
    ]
    found_content = False

    def add_shapes(shapes: Any, slide_number: int, prefix: str = "shape") -> None:
        nonlocal found_content
        for shape_number, shape in enumerate(shapes, start=1):
            evidence = f"PPTX!slide-{slide_number}!{prefix}-{shape_number}"
            text_values = _shape_text(shape)
            for text in text_values:
                found_content = True
                lines.extend(
                    [
                        f"## Evidence: `{evidence}`",
                        "",
                        text,
                        "",
                    ]
                )

            if getattr(shape, "has_table", False):
                rows = [
                    [cell.text for cell in row.cells]
                    for row in shape.table.rows
                ]
                rendered = _markdown_table(rows)
                if rendered:
                    found_content = True
                    lines.extend(
                        [
                            f"## Evidence: `{evidence}!table`",
                            "",
                            rendered,
                            "",
                        ]
                    )

            if getattr(shape, "has_chart", False):
                chart = shape.chart
                rendered = _markdown_table(_chart_rows(chart))
                if not rendered:
                    raise DocumentExtractionError(
                        f"{source_path.name} の {evidence} に抽出不能な chart があります。"
                    )
                title = ""
                if chart.has_title and chart.chart_title.has_text_frame:
                    title = chart.chart_title.text_frame.text.strip()
                heading = f" — {title}" if title else ""
                found_content = True
                lines.extend(
                    [
                        f"## Evidence: `{evidence}!chart`{heading}",
                        "",
                        rendered,
                        "",
                    ]
                )

            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                if not ocr_embedded:
                    raise DocumentExtractionError(
                        f"{source_path.name} の {evidence} に画像があります。"
                        " Tesseract OCR を実行する場合は --ocr-embedded-images を指定してください。"
                    )
                text = _ocr_image_bytes(
                    shape.image.blob,
                    evidence=evidence,
                    ocr_language=ocr_language,
                )
                if text.strip():
                    found_content = True
                    lines.extend(
                        [
                            f"## Evidence: `{evidence}!ocr`",
                            "",
                            text.strip(),
                            "",
                        ]
                    )

            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                add_shapes(shape.shapes, slide_number, f"{prefix}-{shape_number}-group")
            elif shape.shape_type in {
                MSO_SHAPE_TYPE.DIAGRAM,
                MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT,
                MSO_SHAPE_TYPE.LINKED_OLE_OBJECT,
                MSO_SHAPE_TYPE.LINKED_PICTURE,
                MSO_SHAPE_TYPE.IGX_GRAPHIC,
                MSO_SHAPE_TYPE.OLE_CONTROL_OBJECT,
                MSO_SHAPE_TYPE.SCRIPT_ANCHOR,
                MSO_SHAPE_TYPE.WEB_VIDEO,
            }:
                raise DocumentExtractionError(
                    f"{source_path.name} の {evidence} は未対応の構造化 shape "
                    f"({shape.shape_type}) です。内容を別ファイルとして提供してください。"
                )

    for slide_number, slide in enumerate(presentation.slides, start=1):
        add_shapes(slide.shapes, slide_number)
        if slide.has_notes_slide:
            notes = "\n".join(
                shape.text.strip()
                for shape in slide.notes_slide.shapes
                if getattr(shape, "has_text_frame", False) and shape.text.strip()
            ).strip()
            if notes:
                found_content = True
                lines.extend(
                    [
                        f"## Evidence: `PPTX!slide-{slide_number}!notes`",
                        "",
                        notes,
                        "",
                    ]
                )

    if not found_content:
        raise DocumentExtractionError(f"pptx から抽出可能な内容がありません: {source_path.name}")
    return ExtractionResult("\n".join(lines).rstrip() + "\n", "python-pptx")


def _extract_pdf(source_path: Path) -> ExtractionResult:
    try:
        import pdfplumber
    except ImportError as exc:
        raise DocumentExtractionError(
            "pdfplumber が見つかりません。spec-builder/scripts/requirements.txt "
            "をインストールしてください。"
        ) from exc

    lines = [
        f"# PDF 抽出: `{source_path.name}`",
        "",
        "- 抽出方式: pdfplumber（ローカル処理）",
        "- Evidence: `PDF!page-N`",
        "",
    ]
    found_content = False
    unreadable_pages: list[int] = []
    try:
        with pdfplumber.open(source_path) as pdf:
            for page in pdf.pages:
                text = (page.extract_text(layout=True) or "").strip()
                tables = page.extract_tables() or []
                if not text and not tables:
                    unreadable_pages.append(page.page_number)
                    lines.extend(
                        [
                            f"## Evidence: `PDF!page-{page.page_number}`",
                            "",
                            "[抽出不能: テキスト層のないページ。別途ページ画像からのOCR入力が必要]",
                            "",
                        ]
                    )
                    continue
                found_content = True
                lines.extend([f"## Evidence: `PDF!page-{page.page_number}`", ""])
                if text:
                    lines.extend([text, ""])
                for table_number, rows in enumerate(tables, start=1):
                    rendered = _markdown_table(rows)
                    if rendered:
                        lines.extend(
                            [
                                f"### Table `{table_number}`",
                                "",
                                rendered,
                                "",
                            ]
                        )
    except Exception as exc:
        raise DocumentExtractionError(
            f"PDF を安全に読み取れませんでした: {source_path.name}"
        ) from exc

    if not found_content:
        raise DocumentExtractionError(
            f"PDF からテキストを抽出できませんでした: {source_path.name}。"
            " スキャンPDFの場合はページ画像へ変換し、画像入力としてOCRしてください。"
        )
    if unreadable_pages:
        page_list = ", ".join(str(page) for page in unreadable_pages)
        raise DocumentExtractionError(
            f"{source_path.name} のページ {page_list} にテキスト層がありません。"
            " すべてのページを画像OCRしてから再実行してください。"
        )
    return ExtractionResult("\n".join(lines).rstrip() + "\n", "pdfplumber")


def _extract_html(source_path: Path) -> ExtractionResult:
    try:
        from bs4 import BeautifulSoup
    except ImportError as exc:
        raise DocumentExtractionError(
            "beautifulsoup4 が見つかりません。spec-builder/scripts/requirements.txt "
            "をインストールしてください。"
        ) from exc

    try:
        html = source_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise DocumentExtractionError(
            f"HTML はUTF-8で読み取る必要があります: {source_path.name}"
        ) from exc
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "noscript"]):
        node.decompose()
    title = (soup.title.string.strip() if soup.title and soup.title.string else "")
    text = soup.get_text("\n", strip=True)
    if not text:
        raise DocumentExtractionError(f"HTML から内容を抽出できませんでした: {source_path.name}")
    lines = [
        f"# HTML 抽出: `{source_path.name}`",
        "",
        "- 抽出方式: beautifulsoup4（ローカル処理）",
        "- Evidence: `HTML!body`",
    ]
    if title:
        lines.extend(["", f"## Title: {title}"])
    lines.extend(["", "## Evidence: `HTML!body`", "", text])
    return ExtractionResult("\n".join(lines) + "\n", "beautifulsoup4")


def _ocr_pil_image(image: Any, *, evidence: str, ocr_language: str) -> str:
    try:
        import pytesseract
    except ImportError as exc:
        raise DocumentExtractionError(
            "画像OCRには pytesseract が必要です。"
            " spec-builder/scripts/requirements.txt をインストールしてください。"
        ) from exc
    try:
        text = pytesseract.image_to_string(image, lang=ocr_language, timeout=120)
    except pytesseract.TesseractNotFoundError as exc:
        raise DocumentExtractionError(
            "Tesseract OCR 実行ファイルが見つかりません。"
            " Tesseract をローカルにインストールし、必要言語データを配置してください。"
        ) from exc
    except Exception as exc:
        raise DocumentExtractionError(
            f"{evidence} のOCRに失敗しました。言語コードと Tesseract 言語データを確認してください。"
        ) from exc
    if not text.strip():
        raise DocumentExtractionError(f"{evidence} からOCRテキストを取得できませんでした。")
    return text


def _ocr_image_bytes(blob: bytes, *, evidence: str, ocr_language: str) -> str:
    try:
        from PIL import Image
    except ImportError as exc:
        raise DocumentExtractionError(
            "画像OCRには Pillow が必要です。"
            " spec-builder/scripts/requirements.txt をインストールしてください。"
        ) from exc
    with Image.open(BytesIO(blob)) as image:
        return _ocr_pil_image(
            image.copy(),
            evidence=evidence,
            ocr_language=ocr_language,
        )


def _extract_image(source_path: Path, *, ocr_language: str) -> ExtractionResult:
    try:
        from PIL import Image, ImageSequence
    except ImportError as exc:
        raise DocumentExtractionError(
            "画像OCRには Pillow が必要です。"
            " spec-builder/scripts/requirements.txt をインストールしてください。"
        ) from exc

    lines = [
        f"# 画像OCR: `{source_path.name}`",
        "",
        "- 抽出方式: Tesseract OCR / pytesseract（ローカル処理）",
        "- Evidence: `IMAGE!page-N`",
        "",
    ]
    with Image.open(source_path) as image:
        for page_number, frame in enumerate(ImageSequence.Iterator(image), start=1):
            evidence = f"{source_path.name}!page-{page_number}"
            text = _ocr_pil_image(
                frame.copy(),
                evidence=evidence,
                ocr_language=ocr_language,
            ).strip()
            lines.extend(
                [
                    f"## Evidence: `IMAGE!page-{page_number}`",
                    "",
                    text,
                    "",
                ]
            )
    return ExtractionResult("\n".join(lines).rstrip() + "\n", "pytesseract")


def _ocr_relationship_images(
    related_parts: Iterable[Any],
    *,
    prefix: str,
    ocr_language: str,
) -> list[str]:
    lines: list[str] = []
    image_number = 0
    for part in related_parts:
        if not getattr(part, "content_type", "").startswith("image/"):
            continue
        image_number += 1
        evidence = f"{prefix}!image-{image_number}"
        text = _ocr_image_bytes(
            part.blob,
            evidence=evidence,
            ocr_language=ocr_language,
        )
        lines.extend(
            [
                f"## Evidence: `{evidence}!ocr`",
                "",
                text.strip(),
                "",
            ]
        )
    return lines


def _find_libreoffice() -> str:
    configured = os.getenv("SPEC_BUILDER_LIBREOFFICE_PATH")
    candidates = [
        configured,
        shutil.which("soffice"),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/usr/local/bin/soffice",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise DocumentExtractionError(
        "旧 Office 形式の変換には明示オプション --enable-legacy-office と "
        "ローカル LibreOffice が必要です。SPEC_BUILDER_LIBREOFFICE_PATH も設定できます。"
    )


def _extract_legacy(
    source_path: Path,
    *,
    ocr_language: str,
    ocr_embedded: bool,
    enable_legacy_office: bool,
) -> ExtractionResult:
    if not enable_legacy_office:
        raise DocumentExtractionError(
            f"{source_path.suffix} は旧 Office 形式です。"
            " ローカル LibreOffice 変換を明示的に許可する --enable-legacy-office を指定してください。"
        )
    target_extension = {".doc": "docx", ".ppt": "pptx", ".xls": "xlsx"}[source_path.suffix.lower()]
    soffice = _find_libreoffice()
    with tempfile.TemporaryDirectory(prefix="spec-builder-legacy-") as temporary:
        output_dir = Path(temporary)
        profile_dir = output_dir / "lo-profile"
        command = [
            soffice,
            f"-env:UserInstallation=file:///{profile_dir.as_posix()}",
            "--headless",
            "--convert-to",
            target_extension,
            "--outdir",
            str(output_dir),
            str(source_path),
        ]
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )
        converted = output_dir / f"{source_path.stem}.{target_extension}"
        if result.returncode != 0 or not converted.is_file():
            detail = (result.stderr or result.stdout or "no output").strip()
            raise DocumentExtractionError(
                f"LibreOffice 変換に失敗しました: {source_path.name}: {detail}"
            )
        if target_extension == "xlsx":
            from excel_io import WorkbookExtractionError, extract_workbook_markdown

            try:
                extracted_markdown = extract_workbook_markdown(converted)
            except WorkbookExtractionError as exc:
                raise DocumentExtractionError(
                    f"旧Excel変換後の抽出に失敗しました: {source_path.name}. {exc}"
                ) from exc
            processor = "openpyxl"
        else:
            extracted = extract_document_markdown(
                converted,
                ocr_language=ocr_language,
                ocr_embedded=ocr_embedded,
                enable_legacy_office=False,
            )
            extracted_markdown = extracted.markdown
            processor = extracted.processor
        markdown = (
            f"# Legacy Office 変換: `{source_path.name}`\n\n"
            f"- 変換経路: LibreOffice -> {target_extension}\n"
            "- 元ファイルの内容を変更していません\n\n"
            f"{extracted_markdown}"
        )
        return ExtractionResult(markdown, f"libreoffice+{processor}")


def extract_document_markdown(
    source_path: Path,
    *,
    ocr_language: str = "eng",
    ocr_embedded: bool = False,
    enable_legacy_office: bool = False,
) -> ExtractionResult:
    extension = source_path.suffix.lower()
    if extension == ".docx":
        return _extract_docx(
            source_path,
            ocr_language=ocr_language,
            ocr_embedded=ocr_embedded,
        )
    if extension == ".pptx":
        return _extract_pptx(
            source_path,
            ocr_language=ocr_language,
            ocr_embedded=ocr_embedded,
        )
    if extension == ".pdf":
        return _extract_pdf(source_path)
    if extension in {".html", ".htm"}:
        return _extract_html(source_path)
    if extension in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff", ".tif"}:
        return _extract_image(source_path, ocr_language=ocr_language)
    if extension in {".doc", ".ppt", ".xls"}:
        return _extract_legacy(
            source_path,
            ocr_language=ocr_language,
            ocr_embedded=ocr_embedded,
            enable_legacy_office=enable_legacy_office,
        )
    raise DocumentExtractionError(f"ローカル抽出器が未対応の拡張子です: {extension}")
