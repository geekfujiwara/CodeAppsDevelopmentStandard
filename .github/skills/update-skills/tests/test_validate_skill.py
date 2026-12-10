import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from validate_skill import validate_skill


SKILL = """---
name: sample-skill
description: Sample
category: testing
triggers:
  - sample
---
# Sample
"""
REAL_GUID = "-".join(("12345678", "1234", "1234", "1234", "123456789abc"))


class ValidateSkillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.skill = Path(self.temp.name) / "sample-skill"
        self.skill.mkdir()
        (self.skill / "SKILL.md").write_text(SKILL, encoding="utf-8")
        (self.skill / "references").mkdir()
        (self.skill / "scripts").mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_ignores_vendored_node_modules(self):
        dependency = self.skill / "node_modules" / "sample"
        dependency.mkdir(parents=True)
        (dependency / "README.md").write_text(REAL_GUID, encoding="utf-8")
        self.assertEqual(validate_skill(self.skill).errors, [])

    def test_ignores_code_apps_generated_environment_files(self):
        generated = self.skill / "samples" / "demo" / "src" / "generated"
        generated.mkdir(parents=True)
        (generated / "model.ts").write_text(REAL_GUID, encoding="utf-8")
        (self.skill / "samples" / "demo" / "power.config.json").write_text(REAL_GUID, encoding="utf-8")

        self.assertEqual(validate_skill(self.skill).errors, [])

    def test_allows_explicit_example_dataverse_url(self):
        (self.skill / "scripts" / "sample.py").write_text(
            "URL = 'https://example.crm.dynamics.com/'\n", encoding="utf-8"
        )

        self.assertEqual(validate_skill(self.skill).errors, [])

    def test_still_scans_source_files(self):
        (self.skill / "scripts" / "sample.py").write_text(REAL_GUID, encoding="utf-8")
        report = validate_skill(self.skill)
        self.assertEqual(len(report.errors), 1)
        self.assertIn(REAL_GUID, report.errors[0])

    def test_deployment_skills_require_nonblocking_cost_contract(self):
        for name in ("standard", "azure-infra", "azure-apps", "architecture", "foundry-autopilot"):
            with self.subTest(skill=name):
                skill = Path(self.temp.name) / name
                skill.mkdir()
                path = skill / "SKILL.md"
                text = SKILL.replace("sample-skill", name)
                path.write_text(text, encoding="utf-8")
                self.assertEqual(len(validate_skill(skill).errors), 2)

                contract = "\n開発デプロイと費用の共通契約\n月額上限の確定を開始条件にしない\n"
                path.write_text(text + contract, encoding="utf-8")
                self.assertEqual(validate_skill(skill).errors, [])

    def test_azure_rejects_restored_budget_gate_even_with_contract_present(self):
        skill = Path(self.temp.name) / "azure-infra"
        skill.mkdir()
        (skill / "SKILL.md").write_text(
            SKILL.replace("sample-skill", "azure-infra")
            + "\n開発デプロイと費用の共通契約\n月額上限の確定を開始条件にしない\n"
            + "| 1 | 対象の予算 | 実装先と課金上限が確定している |\n",
            encoding="utf-8",
        )
        self.assertIn("課金上限の確定を構築の合格条件に戻さない", validate_skill(skill).errors)


class TemplateManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.skill = Path(self.temp.name) / "sample-skill"
        (self.skill / "references").mkdir(parents=True)
        (self.skill / "scripts").mkdir()
        (self.skill / "SKILL.md").write_text(SKILL, encoding="utf-8")
        self.template = self.skill / "templates" / "sample"
        self.template.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def write_manifest(self, **payload):
        (self.template / "scaffold.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_undeclared_variable_is_an_error(self):
        self.write_manifest(variables=["AGENT_NAME"])
        (self.template / "app.py").write_text("X = '${AGENT_ROLE}'\n", encoding="utf-8")

        errors = validate_skill(self.skill).errors
        self.assertEqual(len(errors), 1)
        self.assertIn("AGENT_ROLE", errors[0])

    def test_declared_variable_passes(self):
        self.write_manifest(variables=["AGENT_NAME"], derivedVariables=["PKG"])
        (self.template / "__PKG__").mkdir()
        (self.template / "__PKG__" / "app.py").write_text("X = '${AGENT_NAME}'\n", encoding="utf-8")

        self.assertEqual(validate_skill(self.skill).errors, [])

    def test_preserved_undeclared_content_variable_passes(self):
        self.write_manifest(preserveUndeclaredVariables=True)
        (self.template / "app.ts").write_text("const value = `${MAX_ITEMS} items`;\n", encoding="utf-8")

        self.assertEqual(validate_skill(self.skill).errors, [])

    def test_preserved_undeclared_path_variable_still_fails(self):
        self.write_manifest(preserveUndeclaredVariables=True)
        (self.template / "__PKG__").mkdir()
        (self.template / "__PKG__" / "app.ts").write_text("export {}\n", encoding="utf-8")

        errors = validate_skill(self.skill).errors
        self.assertEqual(len(errors), 1)
        self.assertIn("PKG", errors[0])

    def test_template_without_manifest_is_not_scanned(self):
        (self.template / "app.ts").write_text("const s = `${count}`;\n", encoding="utf-8")

        report = validate_skill(self.skill)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.warnings, [])

    def test_derived_variable_is_not_required_in_env_example(self):
        (self.skill / "references" / ".env.example").write_text("AGENT_NAME=Auri\n", encoding="utf-8")
        self.write_manifest(variables=["AGENT_NAME"], derivedVariables=["PKG"])
        (self.template / "__PKG__").mkdir()
        (self.template / "__PKG__" / "app.py").write_text("X = '${AGENT_NAME}'\n", encoding="utf-8")

        self.assertEqual(validate_skill(self.skill).warnings, [])

    def test_variable_missing_from_env_example_warns(self):
        (self.skill / "references" / ".env.example").write_text("OTHER=1\n", encoding="utf-8")
        self.write_manifest(variables=["AGENT_NAME"])
        (self.template / "app.py").write_text("X = '${AGENT_NAME}'\n", encoding="utf-8")

        warnings = validate_skill(self.skill).warnings
        self.assertEqual(len(warnings), 1)
        self.assertIn(".env.example", warnings[0])

    def test_template_local_env_example_is_used_before_skill_example(self):
        template_refs = self.template / "references"
        template_refs.mkdir()
        (template_refs / ".env.example").write_text("AGENT_NAME=Auri\n", encoding="utf-8")
        self.write_manifest(variables=["AGENT_NAME"])
        (self.template / "app.py").write_text("X = '${AGENT_NAME}'\n", encoding="utf-8")

        self.assertEqual(validate_skill(self.skill).warnings, [])


    def test_unused_variable_warns_unless_env_only(self):
        self.write_manifest(variables=["AGENT_NAME", "ENV_ID"])
        (self.template / "app.py").write_text("X = '${AGENT_NAME}'\n", encoding="utf-8")
        warnings = validate_skill(self.skill).warnings
        self.assertTrue(any("ENV_ID" in w and "使われていない" in w for w in warnings), warnings)

        self.write_manifest(variables=["AGENT_NAME", "ENV_ID"], envOnly=["ENV_ID"])
        self.assertFalse(any("使われていない" in w for w in validate_skill(self.skill).warnings))

    def test_env_only_must_be_declared(self):
        self.write_manifest(variables=["AGENT_NAME"], envOnly=["ENV_ID"])
        (self.template / "app.py").write_text("X = '${AGENT_NAME}'\n", encoding="utf-8")
        errors = validate_skill(self.skill).errors
        self.assertTrue(any("envOnly" in e and "ENV_ID" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()