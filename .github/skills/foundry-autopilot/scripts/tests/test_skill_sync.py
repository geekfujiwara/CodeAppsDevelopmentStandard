from __future__ import annotations

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"


def load_skill_sync():
    package = types.ModuleType("skill_sync_pkg")
    package.__path__ = [str(PKG_DIR)]
    dataverse = types.ModuleType("skill_sync_pkg.dataverse")
    dataverse.Dataverse = object
    dataverse.eval_agent_key = lambda: "mol"
    dataverse.odata_literal = lambda value: value
    sys.modules["skill_sync_pkg"] = package
    sys.modules["skill_sync_pkg.dataverse"] = dataverse
    spec = importlib.util.spec_from_file_location(
        "skill_sync_pkg.skill_sync", PKG_DIR / "skill_sync.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class SkillSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_skill_sync()

    def parse(self, front_matter: str, body: str = "# Skill\n\n本文の説明です。") -> dict[str, str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "sample"
            root.mkdir()
            path = root / "SKILL.md"
            path.write_text(f"---\n{front_matter}\n---\n\n{body}\n", encoding="utf-8")
            return self.module.parse_skill(path)

    def test_literal_description(self) -> None:
        parsed = self.parse("name: sample\ndescription: |\n  1行目です。\n  2行目です。")
        self.assertEqual(parsed["summary"], "1行目です。\n2行目です。")

    def test_folded_description(self) -> None:
        parsed = self.parse("name: sample\ndescription: >\n  1行目です。\n  2行目です。")
        self.assertEqual(parsed["summary"], "1行目です。 2行目です。")

    def test_quoted_and_single_line_descriptions(self) -> None:
        self.assertEqual(
            self.parse('description: "引用符: を含む説明"')["summary"],
            "引用符: を含む説明",
        )
        self.assertEqual(self.parse("description: 1行の説明")["summary"], "1行の説明")

    def test_empty_description_uses_body_paragraph(self) -> None:
        parsed = self.parse("description: |\n", "# Heading\n\nfallback description")
        self.assertEqual(parsed["summary"], "fallback description")

    def test_long_description_is_bounded(self) -> None:
        parsed = self.parse(f"description: {'x' * 5000}")
        self.assertEqual(len(parsed["summary"]), self.module.SUMMARY_MAX)


if __name__ == "__main__":
    unittest.main()
