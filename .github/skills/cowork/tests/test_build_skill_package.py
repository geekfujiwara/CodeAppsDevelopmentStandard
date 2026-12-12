import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_skill_package.py"
SPEC = importlib.util.spec_from_file_location("build_skill_package", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def create_package(root: Path) -> None:
    (root / "skills" / "approval-assist").mkdir(parents=True)
    (root / "skills" / "approval-assist" / "SKILL.md").write_text(
        "---\n"
        'name: approval-assist\n'
        'description: "Test skill"\n'
        "---\n"
        "\n# Test\n",
        encoding="utf-8",
    )
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "manifestVersion": "1.29",
                "id": "00000000-0000-0000-0000-000000000001",
                "version": "1.0.0",
                "agentSkills": [{"folder": "./skills/approval-assist"}],
                "agentConnectors": [],
            },
        ),
        encoding="utf-8",
    )
    (root / "color.png").write_bytes(b"png")
    (root / "outline.png").write_bytes(b"png")


class BuildSkillPackageTests(unittest.TestCase):
    def test_builder_rejects_undeclared_skill_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            create_package(root)
            (root / "skills" / "private-draft").mkdir()
            (root / "skills" / "private-draft" / "SKILL.md").write_text(
                "---\nname: private-draft\ndescription: Test\n---\n",
                encoding="utf-8",
            )
            output = Path(temporary) / "package.zip"

            with self.assertRaisesRegex(SystemExit, "Undeclared skill"):
                MODULE.build(root, output, skip_visual_output=True)

            self.assertFalse(output.exists())

    def test_builder_rejects_project_specific_skill_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            create_package(root)
            (root / "skills" / "approval-assist" / "private.txt").write_text(
                "DATAVERSE_URL=https://"
                + "private-tenant"
                + ".crm.dynamics.com\n",
                encoding="utf-8",
            )
            output = Path(temporary) / "package.zip"

            with self.assertRaisesRegex(SystemExit, "sanitization failed"):
                MODULE.build(root, output, skip_visual_output=True)

            self.assertFalse(output.exists())

    def test_builder_rejects_project_specific_manifest_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            create_package(root)
            manifest = json.loads(
                (root / "manifest.json").read_text(encoding="utf-8"),
            )
            manifest["developer"] = {
                "name": "Owner",
                "email": "owner@" + "private.example",
            }
            (root / "manifest.json").write_text(
                json.dumps(manifest),
                encoding="utf-8",
            )
            output = Path(temporary) / "package.zip"

            with self.assertRaisesRegex(
                SystemExit,
                "Manifest sanitization failed",
            ):
                MODULE.build(root, output, skip_visual_output=True)

            self.assertFalse(output.exists())

    def test_builder_rejects_unresolved_skill_token(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            create_package(root)
            with (root / "skills" / "approval-assist" / "SKILL.md").open(
                "a",
                encoding="utf-8",
            ) as stream:
                stream.write("\nEndpoint: ${DATAVERSE_ENDPOINT}\n")
            output = Path(temporary) / "package.zip"

            with self.assertRaisesRegex(SystemExit, "Unresolved placeholder"):
                MODULE.build(root, output, skip_visual_output=True)

            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
