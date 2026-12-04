"""Local standard skills are installed deterministically after the release skills."""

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


class LocalAgentSkillTests(unittest.TestCase):
    def source(self, root: Path) -> Path:
        source = root / "agent-skills"
        (source / "new-skill").mkdir(parents=True)
        (source / "new-skill" / "SKILL.md").write_text(
            "---\nname: new-skill\ndescription: local\n---\n\n# New\n", encoding="utf-8"
        )
        overlays = source / "overlays"
        overlays.mkdir()
        (overlays / "powerpoint-builder.md").write_text("Use the local design guide.", encoding="utf-8")
        return source

    def test_local_skill_and_existing_skill_overlay_are_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            installed = root / "installed"
            target = installed / "powerpoint-builder"
            target.mkdir(parents=True)
            skill = target / "SKILL.md"
            skill.write_text("# Remote PowerPoint\n", encoding="utf-8")
            source = self.source(root)
            names, hashes, overlays = MODULE.install_local(installed, source, set(), set())
            self.assertEqual(names, {"new-skill"})
            self.assertEqual(set(hashes), {"new-skill"})
            self.assertIn("Use the local design guide.", skill.read_text(encoding="utf-8"))
            before = skill.read_text(encoding="utf-8")
            MODULE.install_local(installed, source, set(), set())
            self.assertEqual(skill.read_text(encoding="utf-8"), before)
            self.assertEqual(set(overlays), {"powerpoint-builder"})

    def test_overlay_without_a_base_skill_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.source(root)
            with self.assertRaisesRegex(SystemExit, "no installed base skill"):
                MODULE.install_local(root / "installed", source, set(), set())

    def test_partial_install_preserves_the_existing_state_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skills = root / "skills"
            skills.mkdir()
            for name in ("new-skill", "daily-brief"):
                folder = skills / name
                folder.mkdir()
                (folder / MODULE.SKILL_ENTRY).write_text(
                    f"name: {name}\n", encoding="utf-8"
                )
            MODULE.write_state(
                skills, "repo", "tag-v1", ["new-skill", "daily-brief"]
            )
            source = self.source(root)
            argv = [
                "install_agent_skills.py", "--target", str(root),
                "--repo", "repo", "--tag", "tag-v1", "--only", "new-skill",
                "--local-skills-dir", str(source), "--env", str(root / ".env"),
            ]
            with (
                patch.object(MODULE, "release_manifest", return_value=("tag-v1", [])),
                patch.object(MODULE, "install", return_value=[]),
                patch("sys.argv", argv),
            ):
                self.assertEqual(MODULE.main(), 0)
            state = MODULE.read_state(skills)
            self.assertEqual(state["skills"], ["daily-brief", "new-skill"])


if __name__ == "__main__":
    unittest.main()
