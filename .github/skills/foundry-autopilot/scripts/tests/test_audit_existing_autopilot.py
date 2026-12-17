"""Offline contracts for the existing Autopilot audit-and-upgrade route."""
from __future__ import annotations

import importlib.util
import ast
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import scaffold_ai_teammate as scaffold
import install_agent_skills as skill_installer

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
        "AGENTIC_USER_ID": "-" * 36,
        "AGENT_UPN": "agent@example.com",
        "AGENT_INSTANCE_APP_ID": "f" * 36,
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


SKILL_CHECK = {
    "passed": True, "returnCode": 0,
    "outputHash": "check-hash", "outputTail": "ok",
}


def setup_clean_target(root: Path) -> tuple[Path, dict, dict, Path]:
    root.joinpath(".env").write_text(
        "\n".join(f"{key}={value}" for key, value in environment().items()) + "\n",
        encoding="utf-8",
    )
    root.joinpath("autopilot-approval.json").write_text(
        json.dumps({"hiredUserId": environment()["AGENTIC_USER_ID"]}),
        encoding="utf-8",
    )
    package_dir = root / "src" / "sample"
    package_dir.mkdir(parents=True)
    (package_dir / "agent_interface.py").write_text("class AgentInterface: pass\n", encoding="utf-8")
    (package_dir / "host_agent_server.py").write_text(
        "\n".join(scaffold.HOST_PATCH_MARKERS.values()) + "\n"
        + """
from .teams_mention_gate import should_handle_teams_message
from .incoming_files import has_files
from .daily_report import is_report_submission
from .work_identity_visualization import requested_modes
TEAMMATE_WELCOME_MESSAGE = ""
async def acknowledge(message, context):
    return "ack"

async def help_handler(context, state):
    return None

async def process(user_message, context, req, self):
    if is_report_submission(user_message):
        logger.error("Daily report processing stopped")
    ack = await acknowledge(user_message, context) if acknowledge else None
    if not should_handle_teams_message(context.activity):
        return
    await help_handler(context, _)
    if not has_files(context.activity):
        return
    if is_email and not response:
        return
    register_schedule_routes(app, self)
    if request.path == SCHEDULE_ROUTE:
        return await handler(request)
""",
        encoding="utf-8",
    )
    (package_dir / "request_correlation.py").write_text(
        'from .daily_report import is_report_submission\n'
        'def should_capture(context, input_text):\n'
        '    private_report = is_report_submission(input_text or "")\n'
        '    if input_text and not private_report:\n'
        '        return True\n'
        '    return False\n',
        encoding="utf-8",
    )
    dockerfile = package_dir / "foundry-infra" / "Dockerfile"
    dockerfile.parent.mkdir()
    dockerfile.write_text("FROM python:3.12-slim\n", encoding="utf-8")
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
    local_skills = SCRIPTS.parent / "templates" / "foundry-autopilot" / "agent-skills"
    for folder in local_skills.iterdir():
        if folder.is_dir() and (folder / "SKILL.md").is_file():
            shutil.copytree(folder, package_dir / "skills" / folder.name)
    for overlay in (local_skills / "overlays").glob("*.md"):
        skill = package_dir / "skills" / overlay.stem / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(
            f"---\nname: {overlay.stem}\n---\n\n"
            f"{skill_installer.OVERLAY_MARKER}\n"
            f"{overlay.read_text(encoding='utf-8-sig').strip()}\n",
            encoding="utf-8",
        )
    for index in range(manifest["minimumInstalledSkills"] - len(manifest["canonicalSkills"])):
        name = f"base-skill-{index}"
        skill = package_dir / "skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
    (package_dir / "skills" / skill_installer.STATE_FILE).write_text(
        json.dumps({"skills": sorted(
            path.parent.name for path in (package_dir / "skills").glob("*/SKILL.md")
        )}) + "\n", encoding="utf-8",
    )
    (root / "scaffold-plan.json").write_text(json.dumps({
        "agentName": "sample-agent", "displayName": "Sample Agent",
        "namespace": "SampleAgent", "role": "同僚", "personality": "頼れる態度",
        "implementationMode": "full", "blocks": list(scaffold.ALL_BLOCKS),
        "hosting": "foundry-autopilot", "projectRoute": "scaffold",
    }), encoding="utf-8")
    return root, environment(), variables, package_dir


class ExistingAuditTests(unittest.TestCase):
    def test_existing_docker_overlay_adds_pdf_once_without_replacing_custom_steps(self):
        original = "FROM python:3.12-slim\nRUN echo custom\n" + scaffold.OVERLAY_DOCKERFILE
        with tempfile.TemporaryDirectory() as temporary:
            target, _env, variables, package = setup_clean_target(Path(temporary))
            dockerfile = package / "foundry-infra" / "Dockerfile"
            dockerfile.write_text(original, encoding="utf-8")
            with patch.object(audit, "preview_host_file", return_value=b"# verified host\n"):
                pairs = audit.managed_pairs(target, package, SCRIPTS.parent, variables, scaffold)
            planned = pairs[dockerfile.relative_to(target).as_posix()]
            self.assertTrue(planned["mergeSafe"])
            patched = planned["content"].decode()
            self.assertIn(original, patched)
            self.assertIn("libpangoft2-1.0-0", patched)
            self.assertIn("from sample.pdf_documents import render_pdf", patched)
            self.assertEqual(scaffold.reconcile_overlay_dockerfile(patched, "sample"), patched)
            self.assertFalse("libpangoft2" in dockerfile.read_text(encoding="utf-8"))

    def test_removes_only_known_legacy_work_iq_context(self):
        legacy = (
            "# foundry-autopilot: work-iq-context-v1\n"
            "from .work_iq_tools import FOUNDRY_CALL_ID_HEADER, work_iq_gateway_call\n"
            "async def handler(req):\n"
            "                    with work_iq_gateway_call(req.headers.get(FOUNDRY_CALL_ID_HEADER)):\n"
            "                        response = await start_agent_process(\n"
            '                            req, req.app["agent_app"], req.app["adapter"]\n'
            "                        )\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "host.py"
            path.write_text(legacy, encoding="utf-8")
            self.assertTrue(scaffold.patch_work_iq_context(path))
            self.assertNotIn("work_iq_gateway_call", path.read_text(encoding="utf-8"))
            self.assertTrue(scaffold.patch_work_iq_context(path))
            path.write_text("with work_iq_gateway_call(custom): pass\n", encoding="utf-8")
            self.assertFalse(scaffold.patch_work_iq_context(path))

    def test_host_preview_rejects_marker_comments_without_executable_patch_calls(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = Path(temporary) / "host_agent_server.py"
            host.write_text(
                "\n".join(scaffold.HOST_PATCH_MARKERS.values()) + "\n",
                encoding="utf-8",
            )
            self.assertFalse(scaffold.validate_host_patches(host))

    def test_moved_project_resolves_audit_skill_root_from_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / "first-stage.local.json").write_text(
                json.dumps({"skillRoot": "C:/missing/old-machine/skill"}), encoding="utf-8"
            )
            with patch.dict(
                "os.environ",
                {"FOUNDRY_AUTOPILOT_SKILL_ROOT": str(SCRIPTS.parent)},
                clear=True,
            ):
                self.assertEqual(audit.root_from_target(target), SCRIPTS.parent)

    def test_existing_apply_plan_persists_the_current_skill_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            (target / "first-stage.local.json").write_text(
                json.dumps({"skillRoot": "C:/missing/old-machine/skill"}),
                encoding="utf-8",
            )
            with patch.object(
                audit, "preview_host_file",
                return_value=(package / "host_agent_server.py").read_bytes(),
            ):
                pairs = audit.managed_pairs(
                    target, package, SCRIPTS.parent, variables, scaffold
                )
            local = json.loads(
                pairs["first-stage.local.json"]["content"].decode("utf-8")
            )
        self.assertEqual(
            local["skillRoot"], str(SCRIPTS.parent.resolve())
        )

    def test_capability_manifest_covers_all_first_stage_cases_and_work_iq_tools(self) -> None:
        manifest = scaffold.capability_manifest(SCRIPTS.parent)
        self.assertEqual(len(manifest["requiredWorkIqTools"]), 13)
        self.assertEqual(len(manifest["requiredAcceptanceCases"]), 25)
        self.assertIn("workiq-people", manifest["requiredAcceptanceCases"])
        self.assertIn("presentation-brief", manifest["requiredAcceptanceCases"])
        self.assertIn("custom-skill-use", manifest["requiredAcceptanceCases"])
        self.assertIn("profile-photo-reply", manifest["requiredAcceptanceCases"])
        self.assertIn("markdown-bold", manifest["requiredAcceptanceCases"])
        self.assertEqual(
            set(manifest["requiredScenarios"]),
            {
                "image-to-presentation",
                "news-to-presentation",
                "custom-skill-lifecycle",
                "feedback-intake-lifecycle",
            },
        )
        self.assertIn("create_presentation_from_conversation", manifest["managedPromptSection"])
        self.assertIn("record_feedback", manifest["managedPromptSection"])
        package_files = {
            path.name
            for path in (
                SCRIPTS.parent / "templates" / "foundry-autopilot" / "__PKG__"
            ).iterdir()
            if path.is_file()
        }
        self.assertEqual(set(manifest["managedPackageFiles"]), package_files)
        self.assertIn(
            "application_insights_incidents.py",
            manifest["managedTargetScripts"],
        )

    def test_clean_existing_project_has_no_static_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            result = audit.audit_static(target, env, variables, package, SCRIPTS.parent, scaffold)
        self.assertEqual(result["status"], "ready")
        self.assertTrue(result["hostPreview"]["supported"])
        self.assertTrue(result["hostPreview"]["currentHash"])
        self.assertTrue(result["hostPreview"]["expectedHash"])
        self.assertEqual(result["actions"], [])
        self.assertTrue(all(result["capabilityChecks"].values()))

    def test_existing_profile_mutation_requires_the_approved_agent_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(
                Path(temporary)
            )
            (target / "autopilot-approval.json").write_text(
                json.dumps({"hiredUserId": "different-agent-user"}),
                encoding="utf-8",
            )
            result = audit.audit_static(
                target,
                env,
                variables,
                package,
                SCRIPTS.parent,
                scaffold,
            )
        self.assertFalse(
            result["capabilityChecks"]["profile-identity-contract"]
        )
        self.assertEqual(result["status"], "gaps-found")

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

    def test_tooling_manifest_merges_custom_servers_but_flags_stale_managed_server(self):
        manifest = scaffold.capability_manifest(SCRIPTS.parent)
        template = (
            SCRIPTS.parent / "templates" / "foundry-autopilot" / "__PKG__"
            / "ToolingManifest.json"
        ).read_bytes()
        desired = json.loads(template)
        custom = {
            "mcpServers": [
                *desired["mcpServers"][:6],
                {"mcpServerName": "custom-server", "url": "https://example.com/mcp"},
            ]
        }
        merged_bytes, safe = audit.merge_tooling_manifest(
            json.dumps(custom).encode(), template
        )
        merged = json.loads(merged_bytes)
        self.assertTrue(safe)
        self.assertIn("custom-server", {
            item["mcpServerName"] for item in merged["mcpServers"]
        })
        self.assertIn("workiq", {
            item["mcpServerName"] for item in merged["mcpServers"]
        })

        stale = dict(custom)
        stale["mcpServers"] = [
            *custom["mcpServers"],
            {"mcpServerName": "workiq", "allowedTools": ["ask"]},
        ]
        _, safe = audit.merge_tooling_manifest(json.dumps(stale).encode(), template)
        self.assertFalse(safe)

    def test_apply_replaces_legacy_graph_recovery_prompt_but_preserves_other_instructions(self):
        manifest = scaffold.capability_manifest(SCRIPTS.parent)
        legacy_instruction = "Work IQ 失敗時は Graph にフォールバックする。"
        prompt = (
            f"Custom introduction\n\n{manifest['managedPromptMarker']}\n"
            f"{legacy_instruction}\n<!-- /foundry-autopilot-managed-capabilities -->\n"
            "Custom conclusion\n"
        ).encode()
        updated, safe = audit.merge_managed_prompt_status(prompt, manifest)
        self.assertTrue(safe)
        self.assertNotIn("Graph にフォールバックする", updated.decode())
        self.assertIn("同じ操作を Graph", updated.decode())
        self.assertTrue(updated.startswith(b"Custom introduction\n"))
        self.assertTrue(updated.endswith(b"Custom conclusion\n"))

    def test_prompt_and_requirements_are_content_checked_and_deduplicated(self):
        manifest = scaffold.capability_manifest(SCRIPTS.parent)
        prompt = b"Custom introduction\n" + manifest["managedPromptSection"].encode()
        stale = prompt.replace(b"record_feedback", b"old_feedback_tool")
        updated = audit.merge_managed_prompt(stale, manifest)
        self.assertIn(b"Custom introduction", updated)
        self.assertIn(b"record_feedback", updated)
        self.assertNotIn(b"old_feedback_tool", updated)

        current = (
            "python-pptx>=0.6.21\nPillow>=9.0\n"
            "Pillow>=10.0.0\nCUSTOM-EXTRA>=1\n"
        ).encode()
        reconciled, safe = audit.reconcile_requirements(
            current, ["Pillow>=10.0.0", "python-pptx>=1.0.2"]
        )
        self.assertFalse(safe)
        lines = reconciled.decode().splitlines()
        self.assertEqual(lines.count("Pillow>=10.0.0"), 1)
        self.assertEqual(lines.count("python-pptx>=1.0.2"), 1)
        self.assertIn("CUSTOM-EXTRA>=1", lines)

    def test_host_patch_content_changes_are_bound_to_the_existing_plan_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            host = package / "host_agent_server.py"
            with patch.object(
                audit, "preview_host_file", return_value=b"# patched host\n"
            ):
                first = audit.audit_static(
                    target, env, variables, package, SCRIPTS.parent, scaffold
                )
            host.write_text("# materially different host\n", encoding="utf-8")
            with patch.object(
                audit, "preview_host_file", return_value=b"# patched host\n"
            ):
                second = audit.audit_static(
                    target, env, variables, package, SCRIPTS.parent, scaffold
                )
        relative = host.relative_to(target).as_posix()
        self.assertIn(relative, {action["path"] for action in first["actions"]})
        self.assertIn(relative, first["conflicts"])
        baseline = {"measured": True, "status": "passed", "returnCode": 0}
        self.assertNotEqual(
            audit.build_plan(first, baseline, target)["planHash"],
            audit.build_plan(second, baseline, target)["planHash"],
        )

    def test_plan_hash_binds_the_display_name_profile_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(
                Path(temporary)
            )
            first = audit.audit_static(
                target, env, variables, package, SCRIPTS.parent, scaffold
            )
            changed = dict(env, AGENT_DISPLAY_NAME="Other Agent")
            changed_variables = dict(
                variables, AGENT_DISPLAY_NAME="Other Agent"
            )
            second = audit.audit_static(
                target,
                changed,
                changed_variables,
                package,
                SCRIPTS.parent,
                scaffold,
            )
            baseline = {
                "measured": True,
                "status": "passed",
                "returnCode": 0,
            }
            self.assertNotEqual(
                audit.build_plan(first, baseline, target)["planHash"],
                audit.build_plan(second, baseline, target)["planHash"],
            )

    def test_apply_rechecks_the_exact_host_hash_before_any_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            static = audit.audit_static(
                target, env, variables, package, SCRIPTS.parent, scaffold
            )
            plan = audit.build_plan(
                static,
                {"measured": True, "status": "passed", "returnCode": 0},
                target,
            )
            host = package / "host_agent_server.py"
            host.write_text(
                host.read_text(encoding="utf-8") + "\n# changed later\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "changed after"):
                audit.apply_plan(
                    target,
                    target / ".env",
                    SCRIPTS.parent,
                    scaffold,
                    plan,
                    allow_managed_overwrite=True,
                    decisions_path=None,
                )

    def test_unsupported_host_anchor_is_an_explicit_conflict_not_an_apply_opportunity(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            with patch.object(
                audit,
                "preview_host_file",
                side_effect=ValueError("unsupported anchor"),
            ):
                static = audit.audit_static(
                    target, env, variables, package, SCRIPTS.parent, scaffold
                )
        unsupported, = [
            action for action in static["actions"]
            if action["kind"] == "unsupported-preview"
        ]
        self.assertFalse(unsupported["safe"])
        self.assertIn(unsupported["path"], static["conflicts"])

    def test_bounded_managed_prompt_preserves_custom_suffix(self):
        manifest = scaffold.capability_manifest(SCRIPTS.parent)
        current = (
            b"Custom introduction\n\n"
            + manifest["managedPromptSection"].encode()
            + b"\n## Project-specific rule\nKeep this after the managed section.\n"
        )
        updated, safe = audit.merge_managed_prompt_status(current, manifest)
        self.assertTrue(safe)
        self.assertIn(b"Keep this after the managed section.", updated)
        self.assertEqual(
            updated.count(
                b"<!-- foundry-autopilot-managed-capabilities -->"
            ),
            1,
        )
        old_unbounded = (
            b"Custom prefix\n"
            + manifest["managedPromptMarker"].encode()
            + b"\nCustom instruction that has no end marker\n"
        )
        _, safe = audit.merge_managed_prompt_status(old_unbounded, manifest)
        self.assertFalse(safe)

    def test_existing_incomplete_skill_directory_requires_backup_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            skill_dir = package / "skills" / "feedback-intake"
            (skill_dir / "SKILL.md").unlink()
            (skill_dir / "custom-note.txt").write_text("keep me", encoding="utf-8")
            static = audit.audit_static(
                target, env, variables, package, SCRIPTS.parent, scaffold
            )
            self.assertIn(skill_dir.relative_to(target).as_posix(), static["conflicts"])
            self.assertFalse(static["capabilityChecks"]["canonical-skills"])
            plan = audit.build_plan(
                static, {"measured": True, "status": "failed", "returnCode": 2}, target
            )
            with (
                patch.object(audit.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout="", stderr=""
                )),
                patch.object(scaffold, "patch_acknowledgement", return_value=True),
                patch.object(scaffold, "patch_welcome", return_value=True),
                patch.object(scaffold, "patch_mention_gate", return_value=True),
                patch.object(scaffold, "patch_work_iq_context", return_value=True),
                patch.object(scaffold, "patch_turn_handling", return_value=True),
                patch.object(scaffold, "patch_schedule_routes", return_value=True),
                patch.object(scaffold, "patch_silent_email", return_value=True),
                patch.object(audit, "check_installed_skills", return_value=SKILL_CHECK),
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
            backed = (
                Path(applied["backupRoot"])
                / "src/sample/skills/feedback-intake/custom-note.txt"
            )
            self.assertEqual(backed.read_text(encoding="utf-8"), "keep me")

    def test_old_main_layout_gains_missing_runtime_module_and_work_iq_tooling(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            (package / "teams_notice.py").unlink()
            custom = {
                "mcpServers": [{
                    "mcpServerName": "custom-server",
                    "url": "https://custom.example/mcp",
                }]
            }
            (package / "ToolingManifest.json").write_text(
                json.dumps(custom), encoding="utf-8"
            )
            static = audit.audit_static(
                target, env, variables, package, SCRIPTS.parent, scaffold
            )
            self.assertNotIn("src/sample/teams_notice.py", static["conflicts"])
            self.assertNotIn("src/sample/ToolingManifest.json", static["conflicts"])
            plan = audit.build_plan(
                static, {"measured": True, "status": "failed", "returnCode": 2}, target
            )
            with (
                patch.object(scaffold, "patch_acknowledgement", return_value=True),
                patch.object(scaffold, "patch_welcome", return_value=True),
                patch.object(scaffold, "patch_mention_gate", return_value=True),
                patch.object(scaffold, "patch_work_iq_context", return_value=True),
                patch.object(scaffold, "patch_turn_handling", return_value=True),
                patch.object(scaffold, "patch_schedule_routes", return_value=True),
                patch.object(scaffold, "patch_silent_email", return_value=True),
                patch.object(audit, "check_installed_skills", return_value=SKILL_CHECK),
            ):
                applied = audit.apply_plan(
                    target, target / ".env", SCRIPTS.parent, scaffold, plan,
                    allow_managed_overwrite=False, decisions_path=None,
                )
            tooling = audit.load_json(package / "ToolingManifest.json")
            names = {item["mcpServerName"] for item in tooling["mcpServers"]}
            self.assertTrue({"custom-server", "workiq", "dataverse"} <= names)
            self.assertTrue((package / "teams_notice.py").is_file())
            self.assertEqual(
                applied["postApply"]["status"], "ready",
                json.dumps(applied["postApply"], ensure_ascii=False, indent=2),
            )
            compile(
                (package / "teams_notice.py").read_text(encoding="utf-8"),
                "teams_notice.py",
                "exec",
            )
            teammate_tree = ast.parse(
                (package / "teammate_agent.py").read_text(encoding="utf-8")
            )
            relative_imports = {
                node.module for node in ast.walk(teammate_tree)
                if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module
            }
            managed_stems = {
                Path(name).stem
                for name in scaffold.capability_manifest(
                    SCRIPTS.parent
                )["managedPackageFiles"]
                if Path(name).suffix == ".py"
            }
            self.assertIn("teams_notice", relative_imports)
            self.assertTrue((relative_imports & managed_stems) <= {
                path.stem for path in package.glob("*.py")
            })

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
                patch.object(scaffold, "patch_mention_gate", return_value=True),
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

    def test_e2e_always_uses_the_current_canonical_runner(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            stale_runner = target / "scripts" / "test_first_stage.py"
            stale_runner.parent.mkdir(parents=True)
            stale_runner.write_text("# stale\n", encoding="utf-8")
            with patch.object(audit.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout="", stderr=""
            )) as execute:
                audit.run_e2e(target, target / ".env", SCRIPTS.parent)
            command = execute.call_args.args[0]
            self.assertEqual(
                Path(command[1]).resolve(),
                (SCRIPTS / "test_first_stage.py").resolve(),
            )

    def test_existing_baseline_uses_the_pre_upgrade_runner(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            runner = target / "scripts" / "test_first_stage.py"
            runner.parent.mkdir(parents=True)
            runner.write_text("# pre-upgrade runner\n", encoding="utf-8")
            with patch.object(
                audit.subprocess,
                "run",
                return_value=SimpleNamespace(
                    returncode=0, stdout="", stderr=""
                ),
            ) as execute:
                result = audit.run_e2e(
                    target,
                    target / ".env",
                    SCRIPTS.parent,
                    baseline=True,
                )
            self.assertTrue(result["measured"])
            consent_command = execute.call_args_list[0].args[0]
            runner_command = execute.call_args_list[1].args[0]
            self.assertEqual(
                Path(consent_command[1]).resolve(),
                (SCRIPTS / "check_teams_e2e_consent.py").resolve(),
            )
            self.assertEqual(Path(runner_command[1]).resolve(), runner.resolve())
            self.assertNotIn("--baseline", runner_command)

    def test_existing_container_deploy_uses_process_scoped_execution_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            deploy = target / "deploy.ps1"
            deploy.write_text("# reviewed plan\n", encoding="utf-8")
            with patch.object(audit.subprocess, "run", return_value=SimpleNamespace(
                returncode=0
            )) as execute:
                audit.deploy_existing_container(
                    target, deploy, {"AGENT_NAME": "sample"}, SCRIPTS.parent
                )
            command = execute.call_args.args[0]
            self.assertIn("-ExecutionPolicy", command)
            self.assertEqual(command[command.index("-ExecutionPolicy") + 1], "Bypass")
            self.assertEqual(
                execute.call_args.kwargs["env"]["FOUNDRY_AUTOPILOT_SKILL_ROOT"],
                str(SCRIPTS.parent),
            )

    def test_post_e2e_requires_apply_and_runs_after_an_apply_only_update(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            static = audit.audit_static(
                target, env, variables, package, SCRIPTS.parent, scaffold
            )
            static["skillInstallerCheck"] = SKILL_CHECK
            static["capabilityChecks"]["skill-installer-check"] = True
            baseline = {"measured": True, "status": "passed", "returnCode": 0}
            plan = audit.build_plan(static, baseline, target)
            audit.write_report(target, plan)

            with (
                patch.object(sys, "argv", [
                    "audit_existing_autopilot.py", "--target", str(target),
                    "--env", str(target / ".env"), "--post-e2e",
                ]),
                patch.object(audit, "check_installed_skills", return_value=SKILL_CHECK),
                patch.object(audit, "root_from_target", return_value=SCRIPTS.parent),
            ):
                self.assertEqual(audit.main(), 2)

            with (
                patch.object(sys, "argv", [
                    "audit_existing_autopilot.py", "--target", str(target),
                    "--env", str(target / ".env"), "--apply",
                    "--expected-plan-hash", plan["planHash"], "--post-e2e",
                ]),
                patch.object(audit, "apply_plan", return_value={
                    "changed": ["deploy.ps1"],
                    "backupRoot": "",
                    "postApply": {"status": "ready"},
                }),
                patch.object(audit, "run_e2e", return_value={
                    "measured": True, "status": "passed", "returnCode": 0,
                }) as post_e2e,
                patch.object(
                    audit,
                    "prepare_existing_profile_photo",
                    return_value={
                        "mode": "existing-file",
                        "asset": "assets/profile.png",
                    },
                ) as prepare_photo,
                patch.object(audit, "check_installed_skills", return_value=SKILL_CHECK),
                patch.object(audit, "root_from_target", return_value=SCRIPTS.parent),
            ):
                self.assertEqual(audit.main(), 0)
            post_e2e.assert_called_once()
            prepare_photo.assert_called_once()

    def test_apply_rejects_a_plan_hash_that_does_not_match_the_saved_or_live_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            target, env, variables, package = setup_clean_target(Path(temporary))
            static = audit.audit_static(
                target, env, variables, package, SCRIPTS.parent, scaffold
            )
            static["skillInstallerCheck"] = SKILL_CHECK
            static["capabilityChecks"]["skill-installer-check"] = True
            plan = audit.build_plan(
                static, {"measured": True, "status": "passed", "returnCode": 0}, target
            )
            audit.write_report(target, plan)
            with (
                patch.object(sys, "argv", [
                    "audit_existing_autopilot.py", "--target", str(target),
                    "--env", str(target / ".env"), "--apply",
                    "--expected-plan-hash", "wrong-plan-hash",
                ]),
                patch.object(audit, "apply_plan") as apply,
                patch.object(audit, "check_installed_skills", return_value=SKILL_CHECK),
            ):
                self.assertEqual(audit.main(), 2)
            apply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
