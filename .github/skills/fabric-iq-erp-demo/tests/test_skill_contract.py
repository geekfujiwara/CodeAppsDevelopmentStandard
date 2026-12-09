from __future__ import annotations

import re
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]


class SkillContractTests(unittest.TestCase):
    def test_frontmatter_and_workflow_contract(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^name: fabric-iq-erp-demo$")
        self.assertRegex(text, r"(?m)^description:")
        self.assertRegex(text, r"(?m)^category:")
        self.assertRegex(text, r"(?m)^triggers:")
        steps = [int(value) for value in re.findall(r"(?m)^#{2,3}\s+Step\s+(\d+)\b", text)]
        self.assertEqual(steps, list(range(1, len(steps) + 1)))

    def test_documents_current_cowork_route_and_limits(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Power BI", text)
        self.assertIn("Ontology", text)
        self.assertIn("直接", text)
        self.assertIn("引用", text)
        self.assertIn("https://learn.microsoft.com/en-us/fabric/iq/connectors/cowork-overview", text)

    def test_reusable_assets_exist(self) -> None:
        expected = [
            SKILL_DIR / "scripts" / "build_demo_data.py",
            SKILL_DIR / "scripts" / "load_adventureworkslt.js",
            SKILL_DIR / "scripts" / "build_semantic_model_definition.py",
            SKILL_DIR / "scripts" / "deploy_semantic_model.py",
            SKILL_DIR / "scripts" / "build_report_definition.py",
            SKILL_DIR / "scripts" / "build_ontology_definition.py",
            SKILL_DIR / "scripts" / "deploy_ontology.py",
            SKILL_DIR / "scripts" / "verify_ontology_mcp.py",
            SKILL_DIR / "templates" / "demo_jp.sql",
            SKILL_DIR / "templates" / "demo_jp_gold.sql",
            SKILL_DIR / "references" / "deployment-runbook.md",
            SKILL_DIR / "references" / "ontology-model.md",
        ]
        for path in expected:
            self.assertTrue(path.is_file(), path)

    def test_loader_commits_only_after_source_demo_and_gold_checks(self) -> None:
        loader = (SKILL_DIR / "scripts" / "load_adventureworkslt.js").read_text(encoding="utf-8")
        gold = (SKILL_DIR / "templates" / "demo_jp_gold.sql").read_text(encoding="utf-8")
        self.assertIn("withTransaction(pool", loader)
        self.assertIn("assertDemoReconciliation", loader)
        self.assertIn("assertGoldReconciliation", loader)
        self.assertNotIn("rollback().catch", loader)
        for field in ("OrderCountDifference", "LineCountDifference", "TotalDueJPYDifference"):
            self.assertIn(field, gold)


if __name__ == "__main__":
    unittest.main()
