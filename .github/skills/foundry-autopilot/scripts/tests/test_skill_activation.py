"""Named skills load deterministically without trusting host discovery."""

import tempfile
import unittest
from importlib import import_module
from pathlib import Path

from overlay_fixtures import semantic_scope
from test_attachment_and_colleague_overlay import _load_overlay_package

PKG = _load_overlay_package()
MODULE = import_module(f"{PKG}.skill_activation")


class SkillActivationTests(unittest.TestCase):
    def test_exact_named_skill_is_loaded_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "news-digest" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text("# Digest\n\nUse two sources.", encoding="utf-8")
            text = "まず news-digest スキルを使い、news-digest の手順どおり進めて"
            with semantic_scope(PKG, text, skills=["news-digest"]):
                instructions, names = MODULE.activate_requested(text, [root, root])
        self.assertEqual(names, ["news-digest"])
        self.assertIn("Use two sources.", instructions)
        self.assertEqual(instructions.count("AGENT_SKILL"), 2)

    def test_unknown_or_oversized_skill_does_not_activate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(MODULE.activate_requested("unknown-skill を使って", [root]), ("", []))
            skill = root / "oversized" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text("x" * (MODULE.MAX_SKILL_BYTES + 1), encoding="utf-8")
            with semantic_scope(PKG, "Use the supplied procedure", skills=["oversized"]):
                with self.assertRaisesRegex(ValueError, "too large"):
                    MODULE.activate_requested("Use the supplied procedure", [root])

    def test_natural_language_trigger_activates_skill_without_its_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "meeting-follow-up" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text(
                "---\nname: meeting-follow-up\ntriggers:\n  - 会議を終えた\n  - 話があちこち\n---\n# Follow up\n",
                encoding="utf-8",
            )
            text = "会議を終えたところですが、話があちこちに飛びました"
            with semantic_scope(PKG, text, skills=["meeting-follow-up"]):
                instructions, names = MODULE.activate_requested(text, [root])
        self.assertEqual(names, ["meeting-follow-up"])
        self.assertIn("Follow up", instructions)


if __name__ == "__main__":
    unittest.main()
