import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
STANDARD = ROOT / ".github/skills/standard"
SPEC_BUILDER = ROOT / ".github/skills/spec-builder"


class AiDrivenDevelopmentContractTests(unittest.TestCase):
    def test_reference_defines_minimal_spec_loop(self):
        text = (
            STANDARD / "references/ai-driven-development.md"
        ).read_text(encoding="utf-8")
        for requirement in (
            "1〜3 ページ",
            "SPEC.md",
            "AC-*",
            "T-*",
            "fixture",
            "SpecQualityReviewer",
            "AI、確定処理、人間",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, text)

    def test_entrypoints_route_to_minimal_spec_and_independent_review(self):
        for relative in (
            ".github/skills/standard/SKILL.md",
            ".github/skills/spec-builder/SKILL.md",
            ".github/skills/architecture/SKILL.md",
            ".github/agents/GeekPowerCode.agent.md",
            ".github/prompts/quickstart.prompt.md",
        ):
            with self.subTest(relative=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertRegex(text, r"SPEC\.md|最小仕様")
                self.assertIn("SpecQualityReviewer", text)

    def test_review_agent_is_read_only_and_has_no_execution_tool(self):
        path = ROOT / ".github/agents/SpecQualityReviewer.agent.md"
        text = path.read_text(encoding="utf-8")
        frontmatter = text.split("---", 2)[1]
        self.assertIn("name: SpecQualityReviewer", frontmatter)
        tools = re.search(r"tools:\s*(.+)", frontmatter).group(1)
        self.assertNotIn("edit", tools)
        self.assertNotIn("execute", tools)
        self.assertIn("コード・SPEC・テストを編集せず", text)
        self.assertIn("PASS / FAIL / UNVERIFIED", text)

    def test_spec_builder_templates_share_the_acceptance_schema(self):
        skill = (SPEC_BUILDER / "SKILL.md").read_text(encoding="utf-8")
        for requirement in (
            "openpyxl",
            "feature-spec-template.md",
            "acceptance-case-template.json",
            "spec/output/slices/",
            "spec/eval/cases/",
            "--overwrite-doc-templates",
            "document-extraction-licenses.md",
            "python-docx",
            "pytesseract",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, skill)

        template = json.loads(
            (
                SPEC_BUILDER / "references/acceptance-case-template.json"
            ).read_text(encoding="utf-8")
        )
        for field in (
            "id",
            "test_id",
            "given",
            "when",
            "then",
            "must_not",
            "evidence",
            "expected",
            "verifier",
        ):
            with self.subTest(field=field):
                self.assertIn(field, template)

    def test_spec_builder_has_no_external_document_skill_dependency(self):
        converter = (
            SPEC_BUILDER / "scripts/convert_documents.py"
        ).read_text(encoding="utf-8")
        guide = (
            SPEC_BUILDER / "references/conversion-guide.md"
        ).read_text(encoding="utf-8")
        for text in (converter, guide):
            self.assertNotIn("processor\": \"anthropics/skills\"", text)
            self.assertNotIn("agent-ocr で", text)
            self.assertNotIn("pending_skills_markdown", text)
        self.assertIn("外部 AI へ送信しません", converter)
        self.assertIn("Tesseract", guide)
        self.assertIn("document-extraction-licenses.md", guide)

    def test_feature_spec_template_has_business_safety_boundaries(self):
        text = (
            SPEC_BUILDER / "references/feature-spec-template.md"
        ).read_text(encoding="utf-8")
        for requirement in (
            "AI / deterministic / human boundary",
            "Side effects and failure handling",
            "AC",
            "Verifier",
            "Rollback",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, text)


if __name__ == "__main__":
    unittest.main()
