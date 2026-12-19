"""Verify offline installation and drift detection of bundled skills."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "install_agent_skills.py"
SPEC = importlib.util.spec_from_file_location("install_agent_skills", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class BundledAgentSkillTests(unittest.TestCase):
    def run_installer(self, root: Path, *args: str) -> int:
        with patch("sys.argv", ["install_agent_skills.py", "--target", str(root), *args]):
            return MODULE.main()

    def test_real_catalog_installs_offline_and_detects_base_and_overlay_drift(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(self.run_installer(root), 0)
            skills = root / "skills"
            self.assertGreaterEqual(len(list(skills.glob("*/SKILL.md"))), 21)
            self.assertTrue((skills / "LICENSE").is_file())
            self.assertEqual(self.run_installer(root, "--check"), 0)
            skill = skills / "powerpoint-builder" / "SKILL.md"
            skill.write_text(skill.read_text(encoding="utf-8").replace("powerpoint", "changed", 1), encoding="utf-8")
            self.assertEqual(self.run_installer(root, "--check"), 1)
            self.assertEqual(self.run_installer(root, "--only", "powerpoint-builder"), 0)
            self.assertEqual(self.run_installer(root, "--check"), 0)

    def test_missing_source_or_unknown_skill_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(SystemExit, "Bundled skill source is missing"):
                self.run_installer(root, "--bundled-skills-dir", str(root / "missing"))
            with self.assertRaisesRegex(SystemExit, "Unknown skills"):
                self.run_installer(root, "--only", "not-a-skill")

    def test_missing_overlay_base_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "local"
            (source / "overlays").mkdir(parents=True)
            (source / "overlays" / "missing.md").write_text("Overlay", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "no installed base skill"):
                MODULE.assemble(root / "result", MODULE.BUNDLED_SKILLS_DIR, source, set(), set())


if __name__ == "__main__":
    unittest.main()
