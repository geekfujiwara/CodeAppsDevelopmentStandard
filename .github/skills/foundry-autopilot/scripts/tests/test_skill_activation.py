"""Named skills load deterministically without trusting host discovery."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "templates" / "foundry-autopilot" / "__PKG__" / "skill_activation.py"
)
SPEC = importlib.util.spec_from_file_location("skill_activation", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class SkillActivationTests(unittest.TestCase):
    def test_exact_named_skill_is_loaded_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "news-digest" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text("# Digest\n\nUse two sources.", encoding="utf-8")
            instructions, names = MODULE.activate_requested(
                "まず news-digest スキルを使い、news-digest の手順どおり進めて", [root]
            )
        self.assertEqual(names, ["news-digest"])
        self.assertIn("Use two sources.", instructions)
        self.assertEqual(instructions.count("AGENT_SKILL"), 2)

    def test_unknown_or_oversized_skill_does_not_activate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(MODULE.activate_requested("unknown-skill を使って", [root]), ("", []))
            for index in range(MODULE.MAX_SKILLS_PER_TURN + 1):
                skill = root / f"skill-{index}" / "SKILL.md"
                skill.parent.mkdir()
                skill.write_text("# Skill\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "per turn"):
                MODULE.activate_requested(
                    " ".join(f"skill-{index}" for index in range(MODULE.MAX_SKILLS_PER_TURN + 1)),
                    [root],
                )

    def test_natural_language_trigger_activates_skill_without_its_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "meeting-follow-up" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text(
                "---\nname: meeting-follow-up\ntriggers:\n  - 会議を終えた\n  - 話があちこち\n---\n# Follow up\n",
                encoding="utf-8",
            )
            instructions, names = MODULE.activate_requested(
                "会議を終えたところですが、話があちこちに飛びました", [root]
            )
        self.assertEqual(names, ["meeting-follow-up"])
        self.assertIn("Follow up", instructions)


if __name__ == "__main__":
    unittest.main()
