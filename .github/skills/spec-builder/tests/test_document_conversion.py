import json
import argparse
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches
from docx import Document
from openpyxl import Workbook
from pytesseract import TesseractNotFoundError


ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = ROOT / ".github/skills/spec-builder/scripts"
CONVERTER = SCRIPTS / "convert_documents.py"
sys.path.insert(0, str(SCRIPTS))

from convert_documents import extraction_config_for  # noqa: E402
from excel_io import WorkbookExtractionError, extract_workbook_markdown  # noqa: E402
from office_io import DocumentExtractionError, extract_document_markdown  # noqa: E402


class LocalDocumentConversionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name).resolve()
        self.input_path = self.workspace / "input"
        self.staging_path = self.workspace / "staging"
        self.spec_path = self.workspace / "spec/SPEC.md"
        self.docs_path = self.workspace / "docs"
        self.checklist_path = self.workspace / "cache/conversion-checklist.json"
        self.input_path.mkdir()

    def run_converter(
        self, *extra: str, legacy_docs: bool = True
    ) -> subprocess.CompletedProcess[str]:
        output_args = [
            "--spec",
            str(self.spec_path),
        ]
        if legacy_docs:
            output_args.extend(["--docs", str(self.docs_path)])
        return subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(CONVERTER),
                "--input",
                str(self.input_path),
                "--staging",
                str(self.staging_path),
                "--checklist",
                str(self.checklist_path),
                *output_args,
                *extra,
            ],
            cwd=self.workspace,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )

    def test_docx_pptx_and_html_complete_with_local_processors(self):
        document = Document()
        document.add_heading("Requirements", level=1)
        document.add_paragraph("Create a review draft.")
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Field"
        table.cell(0, 1).text = "Rule"
        table.cell(1, 0).text = "Quantity"
        table.cell(1, 1).text = "Must match"
        document.save(self.input_path / "requirements.docx")

        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.title.text = "Approval flow"
        box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
        box.text_frame.text = "Human approval precedes external write."
        presentation.save(self.input_path / "flow.pptx")

        (self.input_path / "index.html").write_text(
            "<html><head><title>Process</title></head>"
            "<body><h1>Review</h1><p>Do not auto-send.</p>"
            "<script>remote()</script></body></html>",
            encoding="utf-8",
        )

        result = self.run_converter()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        docx = (self.staging_path / "requirements.docx.MD").read_text(encoding="utf-8")
        self.assertIn("`DOCX!paragraph-1`", docx)
        self.assertIn("`DOCX!table-1`", docx)
        self.assertIn("Must match", docx)

        pptx = (self.staging_path / "flow.pptx.MD").read_text(encoding="utf-8")
        self.assertIn("`PPTX!slide-1!shape-1`", pptx)
        self.assertIn("Human approval precedes external write.", pptx)

        html = (self.staging_path / "index.html.MD").read_text(encoding="utf-8")
        self.assertIn("`HTML!body`", html)
        self.assertIn("Do not auto-send.", html)
        self.assertNotIn("remote()", html)

        checklist = json.loads(self.checklist_path.read_text(encoding="utf-8"))
        self.assertEqual(
            {item["processor"] for item in checklist},
            {"python-docx", "python-pptx", "beautifulsoup4"},
        )
        self.assertTrue(all(item["is_completed"] for item in checklist))
        self.assertFalse((self.checklist_path.parent / "pending_ocr.json").exists())
        self.assertFalse((self.checklist_path.parent / "pending_skills.json").exists())

    def test_compact_mode_creates_only_single_spec_preview(self):
        (self.input_path / "notes.txt").write_text(
            "Create a review workflow with evidence and approval.",
            encoding="utf-8",
        )

        result = self.run_converter(legacy_docs=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.spec_path.exists())
        self.assertFalse(self.docs_path.exists())

        spec = self.spec_path.read_text(encoding="utf-8")
        for requirement in (
            "PREVIEW - USER APPROVAL REQUIRED",
            "Cowork",
            "Customer journey",
            "subgraph INPUT",
            "<br/>",
            "HTMLレポート例",
            "spec/TEST-PLAN.md",
            "spec/BUILD-BACKLOG.md",
            "```mermaid",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, spec)
        self.assertNotIn("| AC |", spec)
        self.assertNotIn("| T-* |", spec)
        self.assertNotIn("Data contract", spec)
        self.assertNotIn("API contract", spec)
        self.assertLessEqual(spec.count("\n## "), 6)
        self.assertIn("notes.txt", spec)

    def test_existing_spec_is_preserved_until_overwrite_is_explicit(self):
        (self.input_path / "notes.txt").write_text(
            "Initial source.",
            encoding="utf-8",
        )
        first = self.run_converter(legacy_docs=False)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.spec_path.write_text("# Approved project spec\n", encoding="utf-8")

        second = self.run_converter(legacy_docs=False)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("Approved project spec", self.spec_path.read_text(encoding="utf-8"))
        self.assertIn("既存 SPEC を保護", second.stdout)

        overwrite = self.run_converter("--overwrite-spec", legacy_docs=False)
        self.assertEqual(overwrite.returncode, 0, overwrite.stdout + overwrite.stderr)
        self.assertIn(
            "PREVIEW - USER APPROVAL REQUIRED",
            self.spec_path.read_text(encoding="utf-8"),
        )

    def test_pdf_is_extracted_by_page_with_local_parser(self):
        page = SimpleNamespace(
            page_number=1,
            extract_text=lambda layout=True: "Page-level requirement",
            extract_tables=lambda: [[["Field", "Rule"], ["Price", "Review first"]]],
        )

        class FakePdf:
            pages = [page]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_pdfplumber = SimpleNamespace(open=lambda path: FakePdf())
        path = self.workspace / "policy.pdf"
        path.write_bytes(b"not parsed by the fake")
        with patch.dict(sys.modules, {"pdfplumber": fake_pdfplumber}):
            result = extract_document_markdown(path)

        self.assertEqual(result.processor, "pdfplumber")
        self.assertIn("`PDF!page-1`", result.markdown)
        self.assertIn("Review first", result.markdown)

    def test_pdf_partial_extraction_is_not_treated_as_complete(self):
        pages = [
            SimpleNamespace(
                page_number=1,
                extract_text=lambda layout=True: "Readable page",
                extract_tables=lambda: [],
            ),
            SimpleNamespace(
                page_number=2,
                extract_text=lambda layout=True: "",
                extract_tables=lambda: [],
            ),
        ]

        class FakePdf:
            def __init__(self):
                self.pages = pages

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_pdfplumber = SimpleNamespace(open=lambda path: FakePdf())
        path = self.workspace / "partial.pdf"
        path.write_bytes(b"not parsed by the fake")
        with patch.dict(sys.modules, {"pdfplumber": fake_pdfplumber}):
            with self.assertRaisesRegex(
                DocumentExtractionError,
                "ページ 2",
            ):
                extract_document_markdown(path)

    def test_image_ocr_is_local_and_reports_its_evidence(self):
        image_path = self.workspace / "scan.png"
        Image.new("RGB", (20, 20), "white").save(image_path)
        with patch("pytesseract.image_to_string", return_value="Local OCR result"):
            result = extract_document_markdown(
                image_path,
                ocr_language="eng",
            )

        self.assertEqual(result.processor, "pytesseract")
        self.assertIn("`IMAGE!page-1`", result.markdown)
        self.assertIn("Local OCR result", result.markdown)

    def test_multi_frame_image_ocr_emits_every_page(self):
        first = Image.new("RGB", (20, 20), "white")
        second = Image.new("RGB", (20, 20), "black")
        image_path = self.workspace / "scan.tiff"
        first.save(image_path, save_all=True, append_images=[second])
        with patch(
            "pytesseract.image_to_string",
            side_effect=["First page OCR", "Second page OCR"],
        ) as ocr:
            result = extract_document_markdown(image_path)

        self.assertEqual(ocr.call_count, 2)
        self.assertIn("`IMAGE!page-1`", result.markdown)
        self.assertIn("`IMAGE!page-2`", result.markdown)
        self.assertIn("Second page OCR", result.markdown)

    def test_missing_tesseract_is_an_explicit_error(self):
        image_path = self.workspace / "scan.png"
        Image.new("RGB", (20, 20), "white").save(image_path)
        with patch(
            "pytesseract.image_to_string",
            side_effect=TesseractNotFoundError(),
        ):
            with self.assertRaisesRegex(
                DocumentExtractionError,
                "Tesseract OCR 実行ファイルが見つかりません",
            ):
                extract_document_markdown(image_path)

    def test_ocr_language_is_part_of_cache_identity(self):
        english = argparse.Namespace(
            ocr_lang="eng",
            ocr_embedded_images=False,
            enable_legacy_office=False,
        )
        japanese = argparse.Namespace(
            ocr_lang="jpn+eng",
            ocr_embedded_images=False,
            enable_legacy_office=False,
        )
        self.assertNotEqual(
            extraction_config_for(".png", english),
            extraction_config_for(".png", japanese),
        )

    def test_changed_extraction_options_rebuild_staging(self):
        document = Document()
        document.add_paragraph("Approved local parser output.")
        document.save(self.input_path / "requirements.docx")
        first = self.run_converter()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        staging = self.staging_path / "requirements.docx.MD"
        staging.write_text("STALE STAGING", encoding="utf-8")

        second = self.run_converter("--ocr-embedded-images")
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        rebuilt = staging.read_text(encoding="utf-8")
        self.assertNotIn("STALE STAGING", rebuilt)
        self.assertIn("Approved local parser output.", rebuilt)

    def test_legacy_office_requires_explicit_local_conversion(self):
        path = self.workspace / "legacy.doc"
        path.write_bytes(b"not parsed")
        with self.assertRaisesRegex(
            DocumentExtractionError,
            "--enable-legacy-office",
        ):
            extract_document_markdown(path)

    def test_obsolete_pending_manifests_are_removed(self):
        (self.input_path / "notes.txt").write_text(
            "Local extraction only.",
            encoding="utf-8",
        )
        self.checklist_path.parent.mkdir(parents=True)
        (self.checklist_path.parent / "pending_ocr.json").write_text("[]", encoding="utf-8")
        (self.checklist_path.parent / "pending_skills.json").write_text("[]", encoding="utf-8")

        result = self.run_converter()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.checklist_path.parent / "pending_ocr.json").exists())
        self.assertFalse((self.checklist_path.parent / "pending_skills.json").exists())
        self.assertIn("外部 AI へ送信しません", result.stdout)

    def test_powerpoint_chart_values_are_preserved(self):
        chart_data = ChartData()
        chart_data.categories = ["Plan", "Actual"]
        chart_data.add_series("Quantity", (10, 8))
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED,
            Inches(1),
            Inches(2),
            Inches(6),
            Inches(3),
            chart_data,
        )
        path = self.input_path / "chart.pptx"
        presentation.save(path)

        result = extract_document_markdown(path)
        self.assertIn("!chart`", result.markdown)
        self.assertIn("Quantity", result.markdown)
        self.assertIn("Plan", result.markdown)
        self.assertIn("Actual", result.markdown)

    def test_legacy_xls_routes_converted_workbook_through_openpyxl(self):
        source = self.input_path / "legacy.xls"
        source.write_bytes(b"legacy")

        def fake_run(command, **kwargs):
            output_dir = Path(command[command.index("--outdir") + 1])
            workbook = Workbook()
            workbook.active["A1"] = "Legacy row"
            workbook.save(output_dir / "legacy.xlsx")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch("office_io._find_libreoffice", return_value="soffice"), \
             patch("office_io.subprocess.run", side_effect=fake_run):
            result = extract_document_markdown(
                source,
                enable_legacy_office=True,
            )

        self.assertEqual(result.processor, "libreoffice+openpyxl")
        self.assertIn("Legacy row", result.markdown)

    def test_macro_enabled_workbook_is_not_completed_as_cells_only(self):
        path = self.input_path / "macro.xlsm"
        workbook = Workbook()
        workbook.active["A1"] = "Visible value"
        workbook.save(path)
        with ZipFile(path, "a") as archive:
            archive.writestr("xl/vbaProject.bin", b"synthetic-vba")

        with self.assertRaisesRegex(
            WorkbookExtractionError,
            "VBA project",
        ):
            extract_workbook_markdown(path)


if __name__ == "__main__":
    unittest.main()
