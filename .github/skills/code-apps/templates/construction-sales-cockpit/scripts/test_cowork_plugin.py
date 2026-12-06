from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_cowork_plugin import ROOT, build, skill_names

os.environ.setdefault("COWORK_PLUGIN_ID", str(UUID(int=1)))
os.environ.setdefault("COWORK_DEVELOPER_NAME", "Template Test")
os.environ.setdefault("COWORK_DEVELOPER_URL", "https://example.com")
os.environ.setdefault("COWORK_PRIVACY_URL", "https://example.com/privacy")
os.environ.setdefault("COWORK_TERMS_URL", "https://example.com/terms")

PROMPTS_JS = """
import { readFile } from "node:fs/promises"
import { join } from "node:path"
import { transformWithEsbuild } from "vite"
const source = join("src", "crm", "prompts.ts")
const { code } = await transformWithEsbuild(await readFile(source, "utf8"), source)
const { coworkPrompts } = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"))
const args = {
  gapPlan: ["100万円"],
  dealPlan: [{name:"架空案件A"}],
  managerReview: ["今期の自チーム"],
  blockerSupport: ["担当者A", "架空案件A", "入札期限超過"],
  caseReview: [{name:"架空案件A"}],
}
const rendered = Object.fromEntries(Object.entries(coworkPrompts).map(([key, prompt]) => [
  key, typeof prompt === "function" ? prompt(...args[key]) : prompt,
]))
process.stdout.write(JSON.stringify(rendered))
"""

PROMPT_ROUTES = {
    "dailyReport": ("sales-activity-sync", "建設営業日報"),
    "dailyReportInput": ("sales-activity-sync", "営業日報として"),
    "weeklyReport": ("sales-activity-sync", "建設案件の営業報告"),
    "gapPlan": ("target-gap-planner", "今期の受注目標まであと"),
    "dealPlan": ("construction-deal-prep", "発注者課題、入札条件"),
    "managerReview": ("manager-blocker-review", "受注目標・案件進捗・障害"),
    "blockerSupport": ("manager-blocker-review", "障害を取り除く支援プラン"),
    "salesPrep": ("construction-deal-prep", "指定された建設案件について"),
    "bidReview": ("construction-bid-review", "入札準備状況"),
    "caseReview": ("construction-case-review", "該当するTeams会議トランスクリプト"),
}


class CoworkPackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.package = build()

    def test_built_zip_is_skill_only_and_carries_schema_for_each_declared_skill(self):
        with ZipFile(self.package) as package:
            manifest = json.loads(package.read("manifest.json"))
            names = skill_names(manifest)
            self.assertNotIn("agentConnectors", manifest)
            self.assertEqual(len(names), 6)
            self.assertEqual(
                {name for name in package.namelist() if not name.startswith("skills/")},
                {"manifest.json", "color.png", "outline.png"},
            )
            for name in names:
                root = f"skills/{name}"
                skill = package.read(f"{root}/SKILL.md").decode("utf-8")
                schema = package.read(f"{root}/references/crm-schema.md").decode("utf-8")
                self.assertIn("[CRM スキーマ](references/crm-schema.md)", skill)
                self.assertIn("標準 Microsoft Dataverse", schema)
                self.assertRegex(schema, r"`[a-z][a-z0-9]*_crmopportunity`")
                self.assertRegex(schema, r"発注者 \| `[a-z][a-z0-9]*_accountid` \| lookup → `account`")
                self.assertNotRegex(schema, r"https?://")
                self.assertLessEqual(len([p for p in package.namelist() if p.startswith(root + "/")]) - 1, 20)
            self.assertFalse(any("mcp-tools" in name or name.endswith(".json") and name != "manifest.json"
                                 for name in package.namelist()))

    def test_every_existing_crm_prompt_has_a_distinct_target_description(self):
        result = subprocess.run(
            ["node", "--input-type=module", "--eval", PROMPTS_JS],
            cwd=ROOT, check=True, stdout=subprocess.PIPE, encoding="utf-8",
        )
        prompts = json.loads(result.stdout)
        self.assertEqual(set(prompts), set(PROMPT_ROUTES))
        with ZipFile(self.package) as package:
            descriptions = {
                name.rsplit("/", 2)[1]: yaml.safe_load(package.read(name).decode().split("---", 2)[1])["description"]
                for name in package.namelist() if name.endswith("/SKILL.md")
            }
        for key, (target, phrase) in PROMPT_ROUTES.items():
            with self.subTest(prompt=key):
                self.assertIn(phrase, prompts[key])
                self.assertEqual(
                    [name for name, description in descriptions.items() if f"「{phrase}」" in description],
                    [target],
                )

    def test_packager_rejects_a_bundled_connector(self):
        with ZipFile(self.package) as package:
            manifest = json.loads(package.read("manifest.json"))
        manifest["agentConnectors"] = [{"id": "extra-connector"}]
        with self.assertRaisesRegex(ValueError, "must not declare connectors"):
            skill_names(manifest)

    def test_case_review_note_uses_the_crm_history_format(self):
        with ZipFile(self.package) as package:
            skill = package.read("skills/construction-case-review/SKILL.md").decode("utf-8")
        parser = (ROOT / "src" / "crm" / "case-intelligence.ts").read_text(encoding="utf-8")
        marker = re.search(r'CASE_REVIEW_MARKER = "(.+)"', parser)[1]
        labels = re.findall(r'reviewLine\(description, "([^"]+)"\)', parser)
        note = re.search(r"```text\n(.*?)\n```", skill, re.S)[1]
        self.assertEqual(note.splitlines()[0], marker)
        self.assertEqual({line.split(": ", 1)[0] for line in note.splitlines()[1:]}, set(labels))


if __name__ == "__main__":
    unittest.main()
