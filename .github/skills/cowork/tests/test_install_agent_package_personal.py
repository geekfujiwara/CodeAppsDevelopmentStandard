import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import zipfile
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install_agent_package_personal.py"
SPEC = importlib.util.spec_from_file_location("install_agent_package_personal", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def write_package(
    path: Path,
    skills: list[dict],
    skill_name: str = "approval-assist",
    frontmatter_name: str | None = None,
) -> None:
    manifest = {
        "manifestVersion": "1.29",
        "id": "00000000-0000-0000-0000-000000000001",
        "version": "1.0.0",
        "developer": {"name": "Test Developer"},
        "name": {"short": "Approval Assist"},
        "agentSkills": skills,
        "agentConnectors": [],
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr(
            f"skills/{skill_name}/SKILL.md",
            (
                "---\n"
                f"name: {frontmatter_name or skill_name}\n"
                'description: "Test skill"\n'
                "---\n"
                "\n# Test\n"
            ),
        )


class InstallPackageValidationTests(unittest.TestCase):
    def test_read_package_requires_agent_skill_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "valid.zip"
            write_package(package, [{"folder": "./skills/approval-assist"}])

            summary = MODULE.read_package(package)

            self.assertEqual(
                summary["agentSkillFolders"],
                ["skills/approval-assist"],
            )
            self.assertEqual(summary["agentSkills"], 1)
            self.assertEqual(summary["agentConnectors"], 0)

    def test_read_package_rejects_legacy_id_only_skill_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "invalid.zip"
            write_package(package, [{"id": "approval-assist"}])

            with self.assertRaisesRegex(SystemExit, "folder"):
                MODULE.read_package(package)

    def test_read_package_rejects_frontmatter_folder_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "mismatch.zip"
            write_package(
                package,
                [{"folder": "./skills/approval-assist"}],
                frontmatter_name="other-skill",
            )

            with self.assertRaisesRegex(SystemExit, "frontmatter name"):
                MODULE.read_package(package)

    def test_read_package_rejects_undeclared_skill_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "extra-skill.zip"
            write_package(package, [{"folder": "./skills/approval-assist"}])
            with zipfile.ZipFile(package, "a") as archive:
                archive.writestr(
                    "skills/private-draft/SKILL.md",
                    "---\nname: private-draft\ndescription: Draft\n---\n",
                )

            with self.assertRaisesRegex(SystemExit, "宣言されていない"):
                MODULE.read_package(package)

    def test_read_package_rejects_unreferenced_root_member(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "extra-file.zip"
            write_package(package, [{"folder": "./skills/approval-assist"}])
            with zipfile.ZipFile(package, "a") as archive:
                archive.writestr(
                    "secret.js",
                    "const endpoint = 'https://"
                    + "private-tenant"
                    + ".crm.dynamics.com';",
                )

            with self.assertRaisesRegex(SystemExit, "許可されていない member"):
                MODULE.read_package(package)

    def test_read_package_accepts_quoted_frontmatter_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "quoted.zip"
            manifest = {
                "manifestVersion": "1.29",
                "id": "00000000-0000-0000-0000-000000000001",
                "version": "1.0.0",
                "developer": {"name": "Test Developer"},
                "name": {"short": "Approval Assist"},
                "agentSkills": [{"folder": "./skills/approval-assist"}],
                "agentConnectors": [],
            }
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr(
                    "skills/approval-assist/SKILL.md",
                    '---\n'
                    'name: "approval-assist"\n'
                    'description: "Test skill"\n'
                    "---\n",
                )

            self.assertEqual(MODULE.read_package(package)["agentSkills"], 1)

    def test_read_package_accepts_valid_custom_connector_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "connector.zip"
            write_package(package, [{"folder": "./skills/approval-assist"}])
            with zipfile.ZipFile(package, "r") as archive:
                manifest = json.loads(archive.read("manifest.json"))
                skill = archive.read("skills/approval-assist/SKILL.md")
            manifest["agentConnectors"] = [
                {
                    "id": "approval-assist-connector",
                    "toolSource": {
                        "remoteMcpServer": {
                            "mcpServerUrl": (
                                "https://"
                                + "tenant"
                                + ".crm.dynamics.com/api/mcp"
                            ),
                        },
                    },
                },
            ]
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr("skills/approval-assist/SKILL.md", skill)

            summary = MODULE.read_package(package)

            self.assertEqual(summary["agentConnectors"], 1)

    def test_read_package_rejects_connector_url_secret(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "connector-secret.zip"
            write_package(package, [{"folder": "./skills/approval-assist"}])
            with zipfile.ZipFile(package, "r") as archive:
                manifest = json.loads(archive.read("manifest.json"))
                skill = archive.read("skills/approval-assist/SKILL.md")
            secret = "SUPER_" + "SECRET"
            manifest["agentConnectors"] = [
                {
                    "id": "approval-assist-connector",
                    "toolSource": {
                        "remoteMcpServer": {
                            "mcpServerUrl": (
                                "https://"
                                + "probe.example.azurewebsites.net/api/mcp?code="
                                + secret
                            ),
                        },
                    },
                },
            ]
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr("skills/approval-assist/SKILL.md", skill)

            with self.assertRaisesRegex(
                SystemExit,
                "queryまたはfragment",
            ) as caught:
                MODULE.read_package(package)

            self.assertNotIn(secret, str(caught.exception))

    def test_status_does_not_mark_blocked_title_installed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "status.json"
            with mock.patch.object(
                MODULE,
                "launch_info",
                return_value={
                    "name": "Blocked Skill",
                    "developerName": "Test Developer",
                    "version": "1.0.0",
                    "scope": "Personal",
                    "blockStatus": "Blocked",
                    "elementDefinitions": {
                        "agentSkills": [{}],
                        "agentConnectors": [],
                    },
                },
            ):
                MODULE.status(
                    SimpleNamespace(
                        title_id="T_test",
                        evidence_out=str(evidence),
                        allow_interactive=False,
                    ),
                )

            payload = json.loads(evidence.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "not-installed-or-blocked")
            self.assertIsNone(payload["lifecycle"]["packaged"])
            self.assertFalse(payload["lifecycle"]["installed"])


if __name__ == "__main__":
    unittest.main()
