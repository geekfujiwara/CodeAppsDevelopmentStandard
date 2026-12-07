import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import PatternFill
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula


ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / ".github/skills/spec-builder/scripts/convert_documents.py"


class ExcelConversionTests(unittest.TestCase):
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

        workbook = Workbook()
        current = workbook.active
        current.title = "Current"
        current["A1"] = "Step 1"
        current["B2"] = "Review the order"
        current.merge_cells("B2:D2")
        current["B2"].fill = PatternFill("solid", fgColor="FFD9EAF7")
        current["F3"] = ArrayFormula(ref="F3:F3", text="=SUM(B2:D2)")
        current["G3"] = DataTableFormula(ref="G3", r1="F3")
        ai = workbook.create_sheet("AI image")
        ai["A1"] = "Step 1"
        ai["B2"] = "Create an approval draft"
        ai["B2"].fill = PatternFill("solid", fgColor="FFDAF2D0")
        workbook.save(self.input_path / "process.xlsx")

    def run_converter(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(SCRIPT),
                "--input",
                str(self.input_path),
                "--staging",
                str(self.staging_path),
                "--spec",
                str(self.spec_path),
                "--docs",
                str(self.docs_path),
                "--checklist",
                str(self.checklist_path),
                *extra,
            ],
            cwd=self.workspace,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )

    def test_xlsx_is_extracted_with_cell_evidence_and_completed(self):
        result = self.run_converter()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        staging = self.staging_path / "process.xlsx.MD"
        text = staging.read_text(encoding="utf-8")
        self.assertIn("`Current!B2`", text)
        self.assertIn("Review the order", text)
        self.assertIn("`AI image!B2`", text)
        self.assertIn("FFDAF2D0", text)
        self.assertIn('ArrayFormula:{"ref": "F3:F3"', text)
        self.assertIn('DataTableFormula:{"ca": false', text)
        self.assertNotIn("object at 0x", text)
        self.assertNotIn("pending-skills", text)

        checklist = json.loads(self.checklist_path.read_text(encoding="utf-8"))
        self.assertEqual(checklist[0]["processor"], "openpyxl")
        self.assertTrue(checklist[0]["is_completed"])
        self.assertFalse((self.checklist_path.parent / "pending_skills.json").exists())
        self.assertIn(
            "1 完了 / 0 処理待ち",
            (self.docs_path / "index.md").read_text(encoding="utf-8"),
        )

    def test_existing_docs_are_preserved_after_source_change(self):
        first = self.run_converter()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        approved = self.docs_path / "functional-requirements.md"
        approved.write_text("# Approved contract\n\nDo not overwrite.\n", encoding="utf-8")

        workbook_path = self.input_path / "process.xlsx"
        from openpyxl import load_workbook

        workbook = load_workbook(workbook_path)
        workbook["Current"]["B3"] = "New source evidence"
        workbook.save(workbook_path)

        second = self.run_converter()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(
            approved.read_text(encoding="utf-8"),
            "# Approved contract\n\nDo not overwrite.\n",
        )
        self.assertIn("既存 docs を保護しました", second.stdout)
        self.assertIn(
            "New source evidence",
            (self.staging_path / "process.xlsx.MD").read_text(encoding="utf-8"),
        )

    def test_template_overwrite_is_explicit(self):
        first = self.run_converter()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        approved = self.docs_path / "functional-requirements.md"
        approved.write_text("# Approved contract\n", encoding="utf-8")

        result = self.run_converter("--overwrite-doc-templates")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual(
            approved.read_text(encoding="utf-8"),
            "# Approved contract\n",
        )

    def test_external_processor_is_reprocessed_with_local_parser(self):
        first = self.run_converter()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        checklist = json.loads(self.checklist_path.read_text(encoding="utf-8"))
        checklist[0]["processor"] = "anthropics/skills"
        self.checklist_path.write_text(
            json.dumps(checklist, ensure_ascii=False),
            encoding="utf-8",
        )

        result = self.run_converter()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        updated = json.loads(self.checklist_path.read_text(encoding="utf-8"))
        self.assertEqual(updated[0]["processor"], "openpyxl")


if __name__ == "__main__":
    unittest.main()
