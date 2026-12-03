"""Offline contracts for the existing Autopilot audit-and-upgrade route."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import scaffold_ai_teammate as scaffold

SPEC = importlib.util.spec_from_file_location(
    "audit_existing_autopilot", SCRIPTS / "audit_existing_autopilot.py"
)
audit = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = audit
assert SPEC.loader is not None
SPEC.loader.exec_module(audit)


def environment() -> dict[str, str]:
    return {
        "AGENT_NAME": "sample-agent",
        "AGENT_DISPLAY_NAME": "Sample Agent",
        "DATAVERSE_URL": "https://example.crm.dynamics.com/",
        "PUBLISHER_PREFIX": "pfx",
        "FOUNDRY_PROJECT_ENDPOINT": (
            "https://example.services.ai.azure.com/api/projects/example"
        ),
        "WORK_IQ_RUNTIME_TOOLBOX_VERSION": "2",
    }


def decisions() -> dict:
    return {
        "projectRoute": "existing-audit",
        "agentName": "sample-agent",
        "displayName": "Sample Agent",
        "emailEnabled": True,
        "externalEmailEnabled": False,
        "imageGenerationEnabled": True,
        "communicationStyle": {
            "internal": {"tone": "friendly", "emoji": True},
            "external": {"tone": "formal", "emoji": False},
        },
    }


def setup_clean_target(root: Path) -> tuple[Path, dict, dict, Path]:
    root.joinpath(".env").write_text(
        "\n".join(f"{key}={value}" for key, value in environment().items()) + "\n",
        encoding="utf-8",
    )
    package_dir = root / "src" / "sample"
    package_dir.mkdir(parents=True)
    (package_dir / "agent_interface.py").write_text("class AgentInterface: pass\n", encoding="utf-8")
    (package_dir / "host_agent_server.py").write_text("# upstream host\n", encoding="utf-8")
    (package_dir / "prompts").mkdir()
    variables = {
        **environment(),
        **scaffold.policy_variables(decisions()),
        "AGENT_NAMESPACE": "SampleAgent",
        "AGENT_ROLE": "同僚",
        "AGENT_PERSONALITY": "頼れる態度",
        "IMPLEMENTATION_MODE": "full",
        "AGENT_HOSTING": "foundry-autopilot",
        "FEATURE_BLOCKS": ",".join(scaffold.ALL_BLOCKS),
    }
    pairs = audit.managed_pairs(
        root, package_dir, SCRIPTS.parent, variables, scaffold
    )
    for pair in pairs.values():
        pair["destination"].parent.mkdir(parents=True, exist_ok=True)
        pair["destination"].write_bytes(pair["content"])

    manifest = scaffold.capability_manifest(SCRIPTS.parent)
    (package_dir / "requirements.txt").write_text(
        "\n".join(manifest["requiredPackages"]) + "\n", encoding="utf-8"
    )
    for name in manifest["canonicalSkills"]:
        skill = package_dir / "skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
    for index in range(manifest["minimumInstalledSkills"] - len(manifest["canonicalSkills"])):
        name = f"base-skill-{index}"
        skill = package_dir / "skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
    (package_dir / "ToolingManifest.json").write_text(json.dumps({
        "mcpServers": [{
            "mcpServerName": "workiq",
            "allowedTools": manifest["requiredWorkIqTools"],
        }]
    }), encoding="utf-8")
    (package_dir / "prompts" / "system.md").write_text(
        manifest["managedPromptMarker"] + manifest["managedPromptSection"],
        encoding="utf-8",
    )
    (root / "scaffold-plan.json").write_text(json.dumps({
        "agentName": "sample-agent", "displayName": "Sample Agent",
        "namespace": "SampleAgent", "role": "同僚", "personality": "頼れる態度",
        "implementationMode": "full", "blocks": list(scaffold.ALL_BLOCKS),
        "hosting": "foundry-autopilot", "projectRoute": "scaffold",
    }), encoding="utf-8")
    return root, environment(), variables, package_dir


class ExistingAuditTests(unittest.TestCase):
    def test_capability_manifest_covers_all_first_stage_cases_and_work_iq_tools(self) -> None:
        manifest = scaffold.capability_manifest(SCRIPTS.parent)
        self.assertEqual(len(manifest["requiredWorkIqTools"]), 13)
        self.assertEqual(len(manifest["requiredAcceptanceCases"]), 17)
        self.assertIn("create_presentation_from_conversation", manifest["managedPromptSection"])
        self.assertIn("record_feedback", manifest["managedPromptSection"])

    def test_clean_existing_project_has_no_static_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            result = audit.audit_static(target, env, variables, package, SCRIPTS.parent, scaffold)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["actions"], [])
        self.assertTrue(all(result["capabilityChecks"].values()))

    def test_scaffold_records_a_managed_baseline_for_future_safe_upgrades(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target, _env, _variables, package = setup_clean_target(Path(temporary))
            plan = scaffold.build_plan({
                **decisions(),
                "hosting": "foundry-autopilot",
                "projectRoute": "scaffold",
                "implementationMode": "full",
                "preset": "full",
            }, target)
            files = scaffold.write_managed_file_manifest(plan)
            recorded = audit.load_json(target / scaffold.MANAGED_FILE_MANIFEST)
            expected_hash = audit.file_hash(package / "teammate_agent.py")
        self.assertIn("src/sample/teammate_agent.py", files)
        self.assertEqual(
            recorded["files"]["src/sample/teammate_agent.py"],
            expected_hash,
        )

    def test_missing_managed_file_is_a_safe_existing_project_addition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            missing = package / "feedback_intake.py"
            missing.unlink()
            result = audit.audit_static(target, env, variables, package, SCRIPTS.parent, scaffold)
        action = next(item for item in result["actions"] if item["path"].endswith("feedback_intake.py"))
        self.assertEqual(action["kind"], "add")
        self.assertTrue(action["safe"])

    def test_customized_existing_file_requires_explicit_overwrite_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            teammate = package / "teammate_agent.py"
            teammate.write_text(teammate.read_text(encoding="utf-8") + "\n# custom\n", encoding="utf-8")
            static = audit.audit_static(target, env, variables, package, SCRIPTS.parent, scaffold)
            self.assertIn("src/sample/teammate_agent.py", static["conflicts"])
            plan = audit.build_plan(
                static, {"measured": True, "status": "failed", "returnCode": 2}, target
            )
            with (
                patch.object(audit.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout="", stderr=""
                )),
                patch.object(scaffold, "patch_acknowledgement", return_value=True),
                patch.object(scaffold, "patch_welcome", return_value=True),
                patch.object(scaffold, "patch_work_iq_context", return_value=True),
                patch.object(scaffold, "patch_turn_handling", return_value=True),
                patch.object(scaffold, "patch_schedule_routes", return_value=True),
                patch.object(scaffold, "patch_silent_email", return_value=True),
            ):
                with self.assertRaisesRegex(ValueError, "customized"):
                    audit.apply_plan(
                        target, target / ".env", SCRIPTS.parent, scaffold, plan,
                        allow_managed_overwrite=False, decisions_path=None,
                    )
                applied = audit.apply_plan(
                    target, target / ".env", SCRIPTS.parent, scaffold, plan,
                    allow_managed_overwrite=True, decisions_path=None,
                )
            self.assertIn("src/sample/teammate_agent.py", applied["changed"])
            self.assertTrue(any(Path(applied["backupRoot"]).rglob("teammate_agent.py")))

    def test_plan_hash_is_stable_for_the_same_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            static = {"status": "gaps-found", "actions": [{"path": "a.py"}]}
            baseline = {"measured": True, "status": "failed", "returnCode": 2}
            self.assertEqual(
                audit.build_plan(static, baseline, target)["planHash"],
                audit.build_plan(static, baseline, target)["planHash"],
            )


if __name__ == "__main__":
    unittest.main()
