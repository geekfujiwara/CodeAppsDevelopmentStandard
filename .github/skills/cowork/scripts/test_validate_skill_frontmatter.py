"""Tests for Cowork SKILL.md upload frontmatter validation."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("validate_skill_frontmatter.py")
SPEC = importlib.util.spec_from_file_location("validate_skill_frontmatter", SCRIPT)
validator = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(validator)


class SkillFrontmatterTests(unittest.TestCase):
    def write_skill(self, root: Path, folder: str, text: str) -> Path:
        path = root / folder / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_allowed_fields_and_folder_name_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.write_skill(
                root,
                "trade-review",
                "---\n"
                "name: trade-review\n"
                "description: Review approved trade data.\n"
                "license: MIT\n"
                "metadata:\n"
                "  category: operations\n"
                "---\n"
                "# Trade review\n",
            )
            self.assertEqual(validator.validate_skill(path), [])
            self.assertEqual(validator.validate_skills_root(root), 0)

    def test_development_only_top_level_fields_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_skill(
                Path(directory),
                "bad-skill",
                "---\n"
                "name: bad-skill\n"
                "description: Bad upload fields.\n"
                "category: automation\n"
                "triggers:\n"
                "  - trade\n"
                "---\n",
            )
            errors = validator.validate_skill(path)
            self.assertTrue(
                any("category, triggers" in error for error in errors)
            )

    def test_block_scalar_description_is_valid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_skill(
                Path(directory),
                "long-description",
                "---\n"
                "name: long-description\n"
                "description: |\n"
                "  Review approved trade data.\n"
                "  Return a concise report.\n"
                "---\n",
            )
            self.assertEqual(validator.validate_skill(path), [])

    def test_name_must_match_folder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_skill(
                Path(directory),
                "actual-folder",
                "---\n"
                "name: other-name\n"
                "description: Name mismatch.\n"
                "---\n",
            )
            self.assertTrue(
                any("does not match" in error for error in validator.validate_skill(path))
            )

    def test_missing_frontmatter_closes_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_skill(
                Path(directory),
                "missing",
                "# No frontmatter\n",
            )
            self.assertTrue(validator.validate_skill(path))

    def test_quoted_empty_and_non_string_values_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_skill(
                Path(directory),
                "invalid-values",
                "---\n"
                'name: ""\n'
                "description: false # comment\n"
                "---\n",
            )
            errors = validator.validate_skill(path)
            self.assertTrue(any("name must" in error for error in errors))
            self.assertTrue(
                any("description must" in error for error in errors)
            )


if __name__ == "__main__":
    unittest.main()
