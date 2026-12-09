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
            "spec/SPEC.md",
            "TEST-PLAN.md",
            "BUILD-BACKLOG.md",
            "preview / approval / implementation",
            "AC-*",
            "T-*",
            "fixture",
            "SpecQualityReviewer",
            "AI、確定処理、人間",
            "Cowork",
            "KPI カード",
            "バブルチャート",
            "傾向分析",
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

    def test_custom_agents_route_fabric_work_to_fabric_skill(self):
        implementer = (ROOT / ".github/agents/GeekPowerCode.agent.md").read_text(
            encoding="utf-8"
        )
        reviewer = (ROOT / ".github/agents/SpecQualityReviewer.agent.md").read_text(
            encoding="utf-8"
        )
        for text in (implementer, reviewer):
            self.assertIn(".github/skills/fabric/SKILL.md", text)
        implementer_frontmatter = implementer.split("---", 2)[1]
        self.assertIn("Microsoft Fabric", implementer_frontmatter)
        self.assertIn("Fabric IQ", implementer_frontmatter)
        self.assertIn(".github/skills/data-platform/SKILL.md", implementer)
        self.assertIn("Power BI report / semantic model", implementer)
        self.assertIn("製品スキル", implementer)
        self.assertIn("data-platform` へ混ぜず", implementer)
        self.assertIn("definition read-back", reviewer)
        self.assertIn("erp_gold", reviewer)
        self.assertIn("Microsoft Fabric / Fabric IQ 検証", reviewer.split("---", 2)[1])

    def test_spec_builder_templates_share_the_acceptance_schema(self):
        skill = (SPEC_BUILDER / "SKILL.md").read_text(encoding="utf-8")
        for requirement in (
            "openpyxl",
            "feature-spec-template.md",
            "acceptance-case-template.json",
            "spec/SPEC.md",
            "spec/eval/cases/",
            "--legacy-docs",
            "--overwrite-spec",
            "--overwrite-doc-templates",
            "document-extraction-licenses.md",
            "python-docx",
            "pytesseract",
            "test-plan-template.md",
            "build-backlog-template.md",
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
            "30秒で分かる全体像",
            "Customer journey",
            "変えない境界",
            "TEST-PLAN.md",
            "BUILD-BACKLOG.md",
            "Preview decision",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, text)

    def test_cowork_analysis_defaults_are_carried_into_spec_and_architecture(self):
        paths = (
            SPEC_BUILDER / "SKILL.md",
            ROOT / ".github/skills/architecture/SKILL.md",
            ROOT / ".github/skills/cowork/SKILL.md",
            SPEC_BUILDER / "references/feature-spec-template.md",
        )
        for path in paths:
            with self.subTest(path=str(path)):
                text = path.read_text(encoding="utf-8")
                for requirement in (
                    "Cowork",
                    "KPI",
                    "バブル",
                    "傾向",
                    "HTML",
                ):
                    self.assertIn(requirement, text)

    def test_private_spec_inputs_and_staging_are_ignored_by_default(self):
        template = (
            STANDARD / "references/gitignore-template"
        ).read_text(encoding="utf-8")
        self.assertIn("/spec/input/", template)
        self.assertIn("/spec/output/staging/", template)
        self.assertIn("/spec/.cache/", template)
        self.assertIn("/spec/SPEC.md", template)
        self.assertIn("TEST-PLAN.md", template)
        self.assertIn("BUILD-BACKLOG.md", template)
        self.assertIn("confidential data", template)

    def test_converter_defaults_to_single_spec_approval_gate(self):
        converter = (
            SPEC_BUILDER / "scripts/convert_documents.py"
        ).read_text(encoding="utf-8")
        guide = (
            SPEC_BUILDER / "references/conversion-guide.md"
        ).read_text(encoding="utf-8")
        for text in (converter, guide):
            self.assertIn("spec/SPEC.md", text)
            self.assertIn("PREVIEW - USER APPROVAL REQUIRED", text)
            self.assertIn("Customer journey", text)
            self.assertIn("subgraph INPUT", text)
            self.assertIn("<br/>", text)
            self.assertIn("TEST-PLAN.md", text)
            self.assertIn("BUILD-BACKLOG.md", text)
        self.assertIn("legacy_docs_requested", converter)
        self.assertIn("build_compact_spec_doc", converter)
        self.assertIn("args.overwrite_spec", converter)

    def test_broad_development_standard_uses_platform_neutral_filename(self):
        new_path = STANDARD / "references/development-standard.md"
        old_path = STANDARD / "references" / ("power-platform-" + "development-standard.md")
        self.assertTrue(new_path.exists())
        self.assertFalse(old_path.exists())
        for relative in (
            ".github/skills/standard/SKILL.md",
            ".github/skills/README.md",
            ".github/skills/copilot-studio/SKILL.md",
            ".github/skills/dataverse/references/dataverse-guide.md",
            ".github/skills/architecture/references/design-patterns.md",
            "docs/company-standard-next-steps.md",
        ):
            with self.subTest(relative=relative):
                path = ROOT / relative
                if relative.startswith("docs/") and not path.exists():
                    continue
                self.assertIn("development-standard.md", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
