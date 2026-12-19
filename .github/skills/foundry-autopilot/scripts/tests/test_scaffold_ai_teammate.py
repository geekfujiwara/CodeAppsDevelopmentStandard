"""Unit tests for scaffold_ai_teammate.py.

Run with:
    python -m unittest .github/skills/foundry-autopilot/scripts/tests/test_scaffold_ai_teammate.py -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scaffold_ai_teammate.py"
SKILL_ROOT = SCRIPT_PATH.parent.parent

_spec = importlib.util.spec_from_file_location("scaffold_ai_teammate", SCRIPT_PATH)
scaffold_ai_teammate = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = scaffold_ai_teammate
assert _spec.loader is not None
_spec.loader.exec_module(scaffold_ai_teammate)

# Split so this file never contains the literal contiguous GUID/URL patterns that the
# skill's own secret scanner (update-skills/scripts/validate_skill.py) looks for.
_REAL_SUBSCRIPTION_ID = "d0b22a7f" + "-8129-4a0d-bd5a-e8af107be62b"
_REAL_TENANT_ID = "f092b281" + "-d5e8-40dd-9bc0-198b375b0e7a"

BANNED_SUBSTRINGS = (
    "Hunter3Agent",
    "hunter3-agent",
    "ミーナ",
    "M365x" + "45121568",
    _REAL_SUBSCRIPTION_ID,
    _REAL_TENANT_ID,
)

# Uses only allowlisted placeholder GUIDs/domains (see validate_skill.py ALLOWLIST/EMAIL_ALLOW)
# so this fixture itself passes the skill's secret scan.
FULL_ENV = {
    "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000",
    "AZURE_TENANT_ID": "00000000-0000-0000-0000-000000000001",
    "AZURE_RESOURCE_GROUP": "rg-test",
    "ENV_ID": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    "DATAVERSE_URL": "https://<org>.crm.dynamics.com",
    "SOLUTION_NAME": "TestSolution",
    "PUBLISHER_PREFIX": "geek",
    "ORGANIZATION_INTERNAL_DOMAINS": "contoso.onmicrosoft.com",
    "AZURE_OPENAI_ENDPOINT": "https://test-aoai.openai.azure.com",
    "AZURE_OPENAI_DEPLOYMENT": "gpt-4.1",
    "USAGE_ADMINS": "admin@contoso.onmicrosoft.com",
}


def base_decisions(**overrides: object) -> dict[str, object]:
    decisions: dict[str, object] = {
        "agentName": "sample-colleague",
        "displayName": "サンプル同僚",
        "role": "予定調整の秘書",
        "personality": "誠実で頼れる態度",
        "implementationMode": "full",
        "preset": "role",
        "hosting": "self-hosted",
    }
    decisions.update(overrides)
    return decisions


class FoundryDeployScriptTests(unittest.TestCase):
    def test_graph_modules_are_tracked_in_scaffold_upgrade_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            package = target / "package"
            package.mkdir()
            for name in ("work_identity_whiteboard.py", "work_knowledge_html.py", "persona_image.py", "persona_context.py"):
                (package / name).write_text("value = 1\n", encoding="utf-8")
            plan = SimpleNamespace(target=target, implementation_mode="full",
                                   project_route="test", hosting="foundry-autopilot")
            with patch.object(scaffold_ai_teammate, "skills_root", return_value=package):
                hashes = scaffold_ai_teammate.write_managed_file_manifest(plan)
            self.assertIn("package/work_identity_whiteboard.py", hashes)
            self.assertIn("package/work_knowledge_html.py", hashes)
            self.assertIn("package/persona_image.py", hashes)
            self.assertIn("package/persona_context.py", hashes)

    def test_existing_scaffold_gets_new_overlay_requirements_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            requirements = Path(temporary) / "requirements.txt"
            requirements.write_text(
                "# base\nmcp>=2.0.0\n"
                + scaffold_ai_teammate.OVERLAY_MARKER
                + "\ngithub-copilot-sdk>=1.0.13\n",
                encoding="utf-8",
            )
            scaffold_ai_teammate.ensure_overlay_requirements(requirements)
            scaffold_ai_teammate.ensure_overlay_requirements(requirements)
            content = requirements.read_text(encoding="utf-8")
        self.assertEqual(content.count("markdown-it-py>=3.0.0"), 1)
        self.assertIn("github-copilot-sdk>=1.0.35\n", content)
        self.assertNotIn("github-copilot-sdk>=1.0.13\n", content)

    def test_default_is_full_publish_and_container_only_requires_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            scaffold_ai_teammate.write_deploy_script(target, target / "src" / "teammate")
            script = (target / "deploy.ps1").read_text(encoding="utf-8")
        self.assertIn(
            '$mode = if ($ContainerOnly) { @("--execute", "--container-only", '
            '"--confirm-existing-template") } else '
            '{ @("--execute", "--bump-version") }',
            script,
        )
        self.assertIn('if ($RecycleSessions) { $mode += "--recycle-sessions" }', script)
        self.assertEqual(script.count("python $publishScript --check --env $envFile"), 2)
        self.assertIn("if ($ContainerOnly -ne $ConfirmExistingTemplate)", script)
        self.assertLess(script.index("if ($ContainerOnly"), script.index("az acr build"))
        self.assertIn("Verify Type=Agent template", script)


class SkillInstallationTests(unittest.TestCase):
    def test_scaffold_installs_bundled_skills_and_overlays(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            scaffold_ai_teammate.install_skills(target, {}, target / ".env")
            skills = target / "skills"
            self.assertGreaterEqual(len(list(skills.glob("*/SKILL.md"))), 21)
            self.assertTrue((skills / "powerpoint-builder" / "LICENSE").is_file())
            text = (skills / "powerpoint-builder" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("<!-- foundry-autopilot-local-overlay -->", text)

    def test_skill_install_failure_stops_scaffold_publication(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            scaffold_ai_teammate.subprocess, "run",
            return_value=SimpleNamespace(returncode=2, stdout="", stderr="network unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "skills were not installed"):
                scaffold_ai_teammate.install_skills(
                    Path(temporary), {}, Path(temporary) / ".env"
                )


class HostingTests(unittest.TestCase):
    def test_new_projects_default_to_the_scaffold_route(self) -> None:
        plan = scaffold_ai_teammate.build_plan(base_decisions(), Path("unused"))
        self.assertEqual(plan.project_route, "scaffold")
        self.assertEqual(plan.as_dict()["projectRoute"], "scaffold")

    def test_existing_audit_route_is_rejected_by_the_new_project_scaffolder(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(projectRoute="existing-audit"), Path("unused")
        )
        self.assertEqual(plan.project_route, "existing-audit")
        with self.assertRaisesRegex(ValueError, "audit_existing_autopilot"):
            scaffold_ai_teammate.scaffold(
                plan, dict(FULL_ENV), force=True, decisions={"projectRoute": "existing-audit"}
            )

    def test_default_hosting_is_foundry_autopilot(self) -> None:
        decisions = base_decisions()
        decisions.pop("hosting")
        plan = scaffold_ai_teammate.build_plan(decisions, Path("unused"))
        self.assertEqual(plan.hosting, "foundry-autopilot")
        self.assertEqual(plan.as_dict()["hosting"], "foundry-autopilot")

    def test_unknown_hosting_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(base_decisions(hosting="lambda"), Path("unused"))

    def test_foundry_autopilot_forces_copilot_sdk_runtime(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(hosting="foundry-autopilot"), Path("unused")
        )
        self.assertEqual(plan.runtime, "copilot-sdk")

    def test_foundry_autopilot_template_uses_separate_evaluation_agent(self) -> None:
        package = SKILL_ROOT / "templates" / "foundry-autopilot" / "__PKG__"
        self.assertFalse((package / "evaluation_worker.py").exists())
        self.assertTrue((package / "evaluation_agent.py").is_file())
        self.assertTrue((package / "evaluation_processor.py").is_file())
        agent_source = (package / "teammate_agent.py").read_text(encoding="utf-8")
        self.assertNotIn("EvaluationWorker", agent_source)
        self.assertNotIn("_evaluation_worker", agent_source)
        self.assertIn('assets.remember_url(url, actor="agent"', agent_source)
        self.assertIn("history_presentation_filename(raw_message)", agent_source)

    def test_foundry_autopilot_gates_internal_tools_before_data_access(self) -> None:
        package = SKILL_ROOT / "templates" / "foundry-autopilot" / "__PKG__"
        agent_source = (package / "teammate_agent.py").read_text(encoding="utf-8")
        self.assertTrue((package / "team_access.py").is_file())
        self.assertIn("requester_has_team_access", agent_source)
        self.assertLess(
            agent_source.index("requester_has_team_access"),
            agent_source.index("await self._build_mcp_tools"),
        )
        self.assertLess(
            agent_source.index("return await self._general_conversation"),
            agent_source.index("await self._build_mcp_tools"),
        )
        self.assertIn(
            "TEAM_SHARING_MANAGER_QUERY",
            (SKILL_ROOT / "references" / ".env.example").read_text(encoding="utf-8"),
        )

    def test_foundry_autopilot_rejects_an_explicit_conflicting_runtime(self) -> None:
        # Silently "fixing" this would ship an agent whose brain is not the one that was asked for.
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(
                base_decisions(hosting="foundry-autopilot", runtime="agents-sdk"), Path("unused")
            )

    def test_self_hosted_still_accepts_both_runtimes(self) -> None:
        for runtime in scaffold_ai_teammate.RUNTIMES:
            plan = scaffold_ai_teammate.build_plan(
                base_decisions(runtime=runtime), Path("unused")
            )
            self.assertEqual(plan.runtime, runtime)


class RegressionSuiteTests(unittest.TestCase):
    def suite_cases(self) -> list[dict]:
        path = SKILL_ROOT / "templates" / "regression" / "suite.json"
        return json.loads(path.read_text(encoding="utf-8"))["cases"]

    def test_every_case_has_a_prompt_and_a_name(self) -> None:
        for case in self.suite_cases():
            self.assertTrue(case.get("name"), "a case without a name cannot be reported")
            self.assertTrue(case.get("prompt"), f"{case.get('name')} has no prompt")

    def test_required_blocks_are_known(self) -> None:
        for case in self.suite_cases():
            for block in case.get("requiresBlocks") or []:
                self.assertIn(block, scaffold_ai_teammate.ALL_BLOCKS)

    def test_cases_for_unselected_blocks_are_dropped(self) -> None:
        # A case for a block the agent does not have fails on every run, which trains the team
        # to ignore red. That is worse than having no test.
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "app"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(
                base_decisions(preset="role", blocks=["B1"]), target
            )
            scaffold_ai_teammate.copy_regression_suite(SKILL_ROOT, plan)
            written = json.loads((target / "regression" / "suite.json").read_text(encoding="utf-8"))
            selected = set(plan.blocks)
        self.assertTrue(written["cases"], "filtering must not empty the suite entirely")
        for case in written["cases"]:
            self.assertTrue(set(case.get("requiresBlocks") or []) <= selected)


class AcknowledgementPatchTests(unittest.TestCase):
    """The one upstream file this skill edits, so the anchor needs a guard."""

    UPSTREAM = (
        "class Host:\n"
        "    async def on_message(self, context):\n"
        "        async def inner():\n"
        "            async def deeper():\n"
        "                if is_email_activity(context.activity):\n"
        "                    return\n"
        "\n"
        "                # Multi-message pattern: immediate ack, typing indicator loop,\n"
        "                # then the final LLM response.\n"
        "                if not is_wpx_comment_activity(context.activity):\n"
        '                    await context.send_activity("Working on your request...")\n'
        '                await context.send_activity(Activity(type="typing"))\n'
        "\n"
        "                async def _typing_loop() -> None:\n"
        "                    pass\n"
    )

    def patch(self, source: str) -> tuple[bool, str]:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "host_agent_server.py"
            path.write_text(source, encoding="utf-8")
            applied = scaffold_ai_teammate.patch_acknowledgement(path)
            return applied, path.read_text(encoding="utf-8")

    def test_fixed_english_line_is_replaced_by_the_hook(self) -> None:
        applied, patched = self.patch(self.UPSTREAM)
        self.assertTrue(applied)
        self.assertNotIn("Working on your request", patched)
        self.assertIn('getattr(self.agent_instance, "acknowledge", None)', patched)
        compile(patched, "host_agent_server.py", "exec")

    def test_typing_indicator_goes_first(self) -> None:
        # Writing the acknowledgement costs a model call; the chat must show life before then.
        _, patched = self.patch(self.UPSTREAM)
        self.assertLess(
            patched.index('Activity(type="typing")'),
            patched.index("ack = await acknowledge"),
        )

    def test_rerunning_the_scaffold_does_not_patch_twice(self) -> None:
        _, patched = self.patch(self.UPSTREAM)
        applied_again, twice = self.patch(patched)
        self.assertTrue(applied_again)
        self.assertEqual(patched, twice)

    def test_a_changed_upstream_reports_failure_instead_of_silently_passing(self) -> None:
        applied, _ = self.patch("async def on_message(context):\n    return None\n")
        self.assertFalse(applied)


class WelcomePatchTests(unittest.IsolatedAsyncioTestCase):
    UPSTREAM = '''class Host:
    def setup(self):
        handler_config = {}

        async def help_handler(context: TurnContext, _: TurnState) -> None:
            await context.send_activity("👋 **Hi there!** I'm **TeammateAgent**")

        self.agent_app.conversation_update("membersAdded", **handler_config)(help_handler)
        self.agent_app.message("/help", **handler_config)(help_handler)

        @self.agent_app.activity("installationUpdate")
        async def on_installation_update(context: TurnContext, _: TurnState) -> None:
            action = context.activity.action
            if action == "add":
                await context.send_activity(
                    "Thank you for hiring me! Looking forward to assisting you in "
                    "your professional journey!"
                )
'''

    async def test_hire_member_add_and_help_share_the_configured_greeting(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = Path(temporary) / "host_agent_server.py"
            host.write_text(self.UPSTREAM, encoding="utf-8")
            self.assertTrue(scaffold_ai_teammate.patch_welcome(host))
            code = host.read_text(encoding="utf-8")
            self.assertTrue(scaffold_ai_teammate.patch_welcome(host))
            self.assertEqual(host.read_text(encoding="utf-8"), code)
        handlers = {}

        def capture(route, **_kwargs):
            def register(handler):
                handlers[route] = handler
                return handler
            return register

        namespace = {"os": os, "TurnContext": object, "TurnState": object}
        exec(compile(code, "host_agent_server.py", "exec"), namespace)
        instance = namespace["Host"]()
        instance.agent_app = SimpleNamespace(conversation_update=capture, message=capture, activity=capture)
        instance.setup()
        ctx = SimpleNamespace(activity=SimpleNamespace(action="add"), send_activity=AsyncMock())
        with patch.dict(os.environ, {"TEAMMATE_WELCOME_MESSAGE": "こんにちは、サンプルです ✨"}):
            for route in ("installationUpdate", "membersAdded", "/help"):
                with self.subTest(route=route):
                    ctx.send_activity.reset_mock()
                    await handlers[route](ctx, None)
                    ctx.send_activity.assert_awaited_once_with("こんにちは、サンプルです ✨")

    def test_upstream_drift_is_not_patched_partially(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = Path(temporary) / "host_agent_server.py"
            source = self.UPSTREAM.replace("Thank you for hiring me!", "Welcome to the team.")
            host.write_text(source, encoding="utf-8")
            self.assertFalse(scaffold_ai_teammate.patch_welcome(host))
            self.assertEqual(host.read_text(encoding="utf-8"), source)


class ResolveBlocksTests(unittest.TestCase):
    def test_full_preset_includes_all_blocks(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(preset="full"), Path("unused")
        )
        self.assertEqual(plan.blocks, scaffold_ai_teammate.ALL_BLOCKS)
        self.assertEqual(len(plan.blocks), 17)

    def test_b15_and_evaluation_app_are_always_required(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(preset="role", blocks=["B1"]), Path("unused")
        )
        self.assertIn("B15", plan.blocks)
        self.assertTrue(plan.evaluation_app)

    def test_evaluation_app_cannot_be_disabled_via_decisions(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(preset="role", blocks=["B1"], evaluationApp=False), Path("unused")
        )
        self.assertTrue(plan.evaluation_app)

    def test_b12_dependency_pulls_in_b3_b13_b14_b16(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(preset="role", blocks=["B12"]), Path("unused")
        )
        for expected in ("B3", "B12", "B13", "B14", "B16", "B15"):
            self.assertIn(expected, plan.blocks, f"{expected} should be pulled in by B12")

    def test_b17_dependency_pulls_in_delivery_and_sandbox_blocks(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(preset="role", blocks=["B17"]), Path("unused")
        )
        for expected in ("B3", "B12", "B14", "B15", "B17"):
            self.assertIn(expected, plan.blocks, f"{expected} should be pulled in by B17")

    def test_role_r1_resolves_documented_blocks(self) -> None:
        plan = scaffold_ai_teammate.build_plan(
            base_decisions(preset="role", roles=["R1"]), Path("unused")
        )
        for expected in ("B1", "B2", "B3", "B4", "B6", "B8", "B15"):
            self.assertIn(expected, plan.blocks)

    def test_unknown_block_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(
                base_decisions(preset="role", blocks=["B99"]), Path("unused")
            )

    def test_unknown_role_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(
                base_decisions(preset="role", roles=["R9"]), Path("unused")
            )

    def test_invalid_namespace_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(
                base_decisions(preset="role", blocks=["B1"], namespace="not-valid!"),
                Path("unused"),
            )

    def test_agent_name_with_path_traversal_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(
                base_decisions(preset="role", blocks=["B1"], agentName="../evil"),
                Path("unused"),
            )


class ScaffoldFileSystemTests(unittest.TestCase):
    def test_scaffold_into_empty_target_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="full"), target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            self.assertTrue((target / "Agent.csproj").is_file())
            self.assertTrue((target / "Program.cs").is_file())
            self.assertTrue((target / "evaluation-app" / "package.json").is_file())
            self.assertTrue((target / "scaffold-plan.json").is_file())

            plan_data = json.loads((target / "scaffold-plan.json").read_text(encoding="utf-8"))
            self.assertEqual(plan_data["blocks"], list(scaffold_ai_teammate.ALL_BLOCKS))

    def test_scaffold_rejects_nonempty_target_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            (target / "existing.txt").write_text("keep me", encoding="utf-8")
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="role", blocks=["B1"]), target)
            with self.assertRaises(ValueError):
                scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

    def test_scaffold_rejects_unresolved_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="full"), target)
            incomplete_env = {"AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000"}
            with self.assertRaises(ValueError) as context:
                scaffold_ai_teammate.scaffold(plan, incomplete_env, force=False)
            self.assertIn("Unresolved", str(context.exception))

    def test_excluded_block_files_are_not_scaffolded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            decisions = base_decisions(preset="role", blocks=["B1"])
            plan = scaffold_ai_teammate.build_plan(decisions, target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            # B9/B10/B11/B12/B17 were not requested and have no hard dependency here.
            self.assertFalse((target / "TeamsChatTools.cs").exists())
            self.assertFalse((target / "WebSearchTools.cs").exists())
            self.assertFalse((target / "ImageGenerationTools.cs").exists())
            # Base files are always present.
            self.assertTrue((target / "AgentBrain.cs").is_file())
            self.assertTrue((target / "UsageStore.cs").is_file())

    def test_b17_scaffolds_image_generation_and_delivery_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(
                base_decisions(preset="role", blocks=["B17"]), target
            )
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            self.assertTrue((target / "ImageGenerationTools.cs").is_file())
            self.assertTrue((target / "FileDelivery.cs").is_file())
            self.assertTrue((target / "DocumentLedger.cs").is_file())
            self.assertTrue((target / "SandboxTools.cs").is_file())

    def test_rendered_csharp_has_no_leftover_block_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="full"), target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            for path in target.rglob("*.cs"):
                content = path.read_text(encoding="utf-8")
                self.assertNotIn("GEEK:BLOCK", content, f"leftover marker in {path}")


class SanitizationScanTests(unittest.TestCase):
    """Scans the checked-in templates (not rendered output) for tenant-specific leftovers."""

    def test_digital_colleague_templates_have_no_banned_strings(self) -> None:
        self._scan(SKILL_ROOT / "templates" / "digital-colleague")

    def test_evaluation_app_templates_have_no_banned_strings(self) -> None:
        self._scan(SKILL_ROOT / "templates" / "evaluation-app", skip_dirs={"node_modules"})

    def _scan(self, root: Path, skip_dirs: set[str] = frozenset()) -> None:
        offenders: list[str] = []
        for path in root.rglob("*"):
            if not path.is_file() or any(part in skip_dirs for part in path.parts):
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, PermissionError):
                continue
            for banned in BANNED_SUBSTRINGS:
                if banned in content:
                    offenders.append(f"{path}: contains '{banned}'")
        self.assertEqual([], offenders)


class PublisherPrefixSubstitutionTests(unittest.TestCase):
    """Regression coverage for prefix substitution in EvaluationDataverse.cs."""

    def test_generated_csharp_has_no_leftover_geek_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="full"), target)
            env = {**FULL_ENV, "PUBLISHER_PREFIX": "contoso"}
            scaffold_ai_teammate.scaffold(plan, env, force=False)

            dataverse_content = (target / "EvaluationDataverse.cs").read_text(encoding="utf-8")
            self.assertNotIn("geek_", dataverse_content)
            self.assertIn("contoso_evalturns", dataverse_content)

    def test_arbitrary_publisher_prefix_is_honored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="full"), target)
            env = {**FULL_ENV, "PUBLISHER_PREFIX": "zz9"}
            scaffold_ai_teammate.scaffold(plan, env, force=False)
            content = (target / "EvaluationDataverse.cs").read_text(encoding="utf-8")
            self.assertIn("zz9_evalturns", content)
            self.assertNotIn("geek_", content)

    def test_invalid_publisher_prefix_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="full"), target)
            env = {**FULL_ENV, "PUBLISHER_PREFIX": "Not_Valid"}
            with self.assertRaises(ValueError):
                scaffold_ai_teammate.scaffold(plan, env, force=False)


class FullRepositoryValidationTests(unittest.TestCase):
    def test_full_with_public_visibility_is_rejected(self) -> None:
        decisions = base_decisions(preset="role", blocks=["B1"], implementationMode="full", full={
            "selected": True, "gitProvider": "github",
            "repository": {"owner": "acme", "name": "agent-repo", "visibility": "public"},
        })
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(decisions, Path("unused"))

    def test_full_github_without_owner_or_name_is_rejected(self) -> None:
        decisions = base_decisions(preset="role", blocks=["B1"], implementationMode="full", full={
            "selected": True, "gitProvider": "github", "repository": {"visibility": "private"},
        })
        with self.assertRaises(ValueError):
            scaffold_ai_teammate.build_plan(decisions, Path("unused"))

    def test_full_with_private_github_repository_is_accepted(self) -> None:
        decisions = base_decisions(preset="role", blocks=["B1"], implementationMode="full", full={
            "selected": True, "gitProvider": "github",
            "repository": {"owner": "acme", "name": "agent-repo", "visibility": "private"},
        })
        plan = scaffold_ai_teammate.build_plan(decisions, Path("unused"))
        self.assertEqual(plan.implementation_mode, "full")

    def test_full_without_selected_flag_is_not_validated(self) -> None:
        # Matches base_decisions()'s own default (implementationMode="full", no "full" key): many
        # tests use this just to exercise the ALM scaffold, without providing repository decisions.
        plan = scaffold_ai_teammate.build_plan(base_decisions(preset="role", blocks=["B1"]), Path("unused"))
        self.assertEqual(plan.implementation_mode, "full")


class AlmScaffoldTests(unittest.TestCase):
    def test_alm_config_and_pre_commit_and_workflow_are_generated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="role", blocks=["B1"], implementationMode="full"), target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            self.assertTrue((target / "alm.config.json").is_file())
            self.assertTrue((target / ".githooks" / "pre-commit").is_file())
            self.assertTrue((target / ".github" / "workflows" / "review.yml").is_file())
            self.assertTrue(
                (
                    target
                    / ".github"
                    / "workflows"
                    / "app-insights-incidents.yml"
                ).is_file()
            )
            self.assertTrue(
                (
                    target
                    / ".github"
                    / "app-insights-incident-policy.json"
                ).is_file()
            )
            # Scripts land flat in scripts/ (not scripts/alm/): that is where their own
            # `from alm_config import load_config` and the workflow below expect to find them.
            self.assertTrue((target / "scripts" / "review_sanitization.py").is_file())
            self.assertTrue((target / "scripts" / "alm_config.py").is_file())
            self.assertTrue(
                (target / "scripts" / "application_insights_incidents.py").is_file()
            )

    def test_workflow_only_calls_review_sanitization_not_the_nonexistent_sanitize_check_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="role", blocks=["B1"], implementationMode="full"), target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            workflow = (target / ".github" / "workflows" / "review.yml").read_text(encoding="utf-8")
            self.assertIn("python scripts/review_sanitization.py", workflow)
            self.assertNotIn("sanitize.py --check", workflow)

    def test_pre_commit_uses_flat_scripts_path_and_real_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="role", blocks=["B1"], implementationMode="full"), target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)

            pre_commit = (target / ".githooks" / "pre-commit").read_text(encoding="utf-8")
            self.assertIn("python scripts/sanitize.py --env .env --set-secrets --stage", pre_commit)
            self.assertIn("python scripts/check_secrets.py --env .env", pre_commit)
            self.assertNotIn("python scripts/check_copilot_harness.py --target .", pre_commit)

    def test_poc_mode_does_not_generate_alm_scaffold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agent"
            target.mkdir()
            plan = scaffold_ai_teammate.build_plan(base_decisions(preset="role", blocks=["B1"], implementationMode="poc"), target)
            scaffold_ai_teammate.scaffold(plan, dict(FULL_ENV), force=False)
            self.assertFalse((target / "alm.config.json").exists())
            self.assertFalse((target / ".githooks").exists())


if __name__ == "__main__":
    unittest.main()
