"""First-stage contracts are tested offline; never call a tenant from unit tests."""
from __future__ import annotations

import importlib.util
import asyncio
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import scaffold_ai_teammate as scaffold
import run_first_stage as runner

spec = importlib.util.spec_from_file_location("first_stage_acceptance", SCRIPTS / "test_first_stage.py")
acceptance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acceptance)


def answers(**updates):
    values = {
        "agentName": "sample-colleague", "displayName": "Sample",
        "externalEmailEnabled": False, "imageGenerationEnabled": False,
        "profileImage": {"mode": "file", "path": "icon.png"},
        "resourceGroup": {"mode": "new", "name": ""},
        "communicationStyle": {"internal": {"tone": "friendly", "emoji": True},
                               "external": {"tone": "formal", "emoji": False}},
    }
    values.update(updates)
    return values


class DecisionTests(unittest.TestCase):
    def test_minimal_answers_need_no_cost_goal_or_feature_choices(self):
        runner.validate_decisions(answers())
        self.assertIn("フレンドリー", scaffold.communication_style(answers()))

    def test_opt_ins_require_real_boolean_answers(self):
        for key in ("externalEmailEnabled", "imageGenerationEnabled"):
            for invalid in (None, "false", 1):
                with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                    runner.validate_decisions(answers(**{key: invalid}))

    def test_no_non_autopilot_fallback(self):
        for change in ({"hosting": "self-hosted"}, {"runtime": "agents-sdk"}):
            with self.assertRaises(ValueError):
                runner.validate_decisions(answers(**change))

    def test_resource_group_choice_must_be_confirmed(self):
        for choice in (None, {}, {"mode": "reuse"}, {"mode": "existing", "name": ""}):
            with self.subTest(choice=choice), self.assertRaisesRegex(ValueError, "resourceGroup"):
                runner.validate_decisions(answers(resourceGroup=choice))
        runner.validate_decisions(answers(resourceGroup={"mode": "existing", "name": "confirmed-rg"}))

    def test_existing_foundry_project_requires_matching_existing_group(self):
        foundry = {
            "mode": "existing",
            "account": "existing-foundry-account",
            "project": "existing-foundry-project",
            "location": "supportedregion",
        }
        runner.validate_decisions(answers(
            resourceGroup={"mode": "existing", "name": "existing-foundry-rg"},
            foundryProject=foundry,
        ))
        with self.assertRaisesRegex(ValueError, "existing resourceGroup"):
            runner.validate_decisions(answers(foundryProject=foundry))

    def test_generated_profile_requires_image_generation(self):
        with self.assertRaisesRegex(ValueError, "imageGenerationEnabled=true"):
            runner.validate_decisions(answers(
                imageGenerationEnabled=False,
                profileImage={"mode": "generate", "prompt": "A simple avatar"},
            ))
        with self.assertRaisesRegex(ValueError, "imageGenerationEnabled=true"):
            scaffold.build_plan(answers(
                imageGenerationEnabled=False,
                profileImage={"mode": "generate", "prompt": "A simple avatar"},
            ), Path("unused"))

    def test_no_optional_reduction_of_standard_features(self):
        blocks = scaffold.resolve_blocks(answers(blocks=["B1"], preset="role"))
        self.assertEqual(set(blocks), set(scaffold.ALL_BLOCKS) - {"B17"})
        self.assertIn("B17", scaffold.resolve_blocks(answers(imageGenerationEnabled=True)))

    def test_generated_env_carries_safety_and_image_answers(self):
        plan = scaffold.build_plan(answers(), Path("unused"))
        env = scaffold.runtime_settings(plan, answers())
        self.assertEqual(env["EXTERNAL_EMAIL_ENABLED"], "false")
        self.assertEqual(env["IMAGE_GENERATION_ENABLED"], "false")
        self.assertEqual(env["SCHEDULE_ENABLED"], "true")

    def test_runnable_test_and_answers_are_scaffolded(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / "regression").mkdir()
            plan = scaffold.build_plan(answers(), target)
            scaffold.copy_first_stage(SCRIPTS.parent, plan, answers())
            self.assertTrue((target / "scripts" / "test_first_stage.py").is_file())
            self.assertTrue((target / "scripts" / "run_first_stage.py").is_file())
            self.assertEqual(runner.skill_root(target), SCRIPTS.parent)
            self.assertIn("autopilot-approval.json", (target / ".gitignore").read_text())

    def test_generated_deploy_uses_shared_build_and_preflight(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            scaffold.write_deploy_script(target, target / "src" / "package")
            generated = (target / "deploy.ps1").read_text()
            infrastructure = (target / "infra/foundry-public.json").read_bytes()
        self.assertIn("build_autopilot_image.py", generated)
        self.assertIn("--check --env $envFile", generated)
        self.assertIn("$ConfirmExistingTemplate", generated)
        self.assertIn("provision_foundry.py", generated)
        self.assertNotIn("$ReuseFoundry", generated)
        self.assertLess(generated.index("provision_foundry.py"), generated.index("--check --env $envFile"))
        self.assertLess(generated.index("--check --env $envFile"), generated.index("build_autopilot_image.py"))
        self.assertEqual(infrastructure, (SCRIPTS.parent / "templates/foundry-public/azuredeploy.json").read_bytes())

    def test_generated_deploy_skips_provision_for_an_existing_foundry_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary).resolve()
            scaffold.write_deploy_script(
                target, target / "src" / "package", reuse_existing_foundry=True
            )
            generated = (target / "deploy.ps1").read_text(encoding="utf-8")

        self.assertIn("$ReuseExistingFoundry = $true", generated)
        self.assertIn("if (-not $ContainerOnly -and -not $ReuseExistingFoundry)", generated)

    def test_scaffold_persists_confirmed_group_and_default_image_without_cloud_access(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary).resolve()
            decisions = answers(resourceGroup={"mode": "existing", "name": "confirmed-rg"})
            plan = scaffold.build_plan(decisions, target)
            with (patch.object(scaffold, "scaffold_foundry_autopilot", return_value=set()),
                  patch.object(scaffold, "place_profile_image"),
                  patch.object(scaffold, "render_tree", return_value=set())):
                scaffold.scaffold(plan, {}, False, decisions)
            values = scaffold.load_dotenv(target / ".env")
            self.assertEqual(values["AZURE_RESOURCE_GROUP_MODE"], "existing")
            self.assertEqual(values["AZURE_RESOURCE_GROUP"], "confirmed-rg")
            self.assertEqual(values["AGENT_IMAGE_NAME"], decisions["agentName"])

    @unittest.skipUnless(shutil.which("powershell"), "Windows PowerShell is not installed")
    def test_generated_powershell_has_valid_syntax(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary).resolve()
            scaffold.write_deploy_script(target, target / "src" / "package")
            path = str(target / "deploy.ps1").replace("'", "''")
            command = (
                "$tokens = $null; $errors = $null; "
                f"[void][System.Management.Automation.Language.Parser]::ParseFile('{path}', "
                "[ref]$tokens, [ref]$errors); "
                "if ($errors.Count) { $errors | Write-Error; exit 1 }"
            )
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                    capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("powershell"), "Windows PowerShell is not installed")
    def test_generated_powershell_runs_with_quoted_env_and_mocked_cloud_commands(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary).resolve()
            package = target / "src" / "package"
            package.mkdir(parents=True)
            scaffold.write_deploy_script(target, package)
            (target / ".env").write_text(
                'AZURE_RESOURCE_GROUP_MODE="new"\nACR_LOGIN_SERVER="newregistry.azurecr.io"\n'
                'AGENT_IMAGE_NAME="newagent"\n', encoding="utf-8")
            script = r'''
$ErrorActionPreference = "Stop"
$script:calls = @()
function python {
    if ($args[0] -eq "-c") {
        & '__PYTHON__' @args
        if ($LASTEXITCODE -ne 0) { throw "dotenv reader failed" }
        return
    }
    $script:calls += ,@($args)
    $global:LASTEXITCODE = 0
}
function az {
    $registryIndex = [array]::IndexOf($args, "--registry") + 1
    $imageIndex = [array]::IndexOf($args, "--image") + 1
    if ($args[$registryIndex] -ne "newregistry") { throw "Registry includes quotes" }
    if ($args[$imageIndex] -notmatch "^newagent:\d+$") { throw "Invalid image tag" }
    $global:LASTEXITCODE = 0
}
& '__DEPLOY__' -UseAzureCli
if ($script:calls.Count -ne 4) { throw "Unexpected cloud command sequence" }
if ($script:calls[0][0] -notlike "*provision_foundry.py") { throw "Provision must come first" }
if ($script:calls[1][1] -ne "--check") { throw "Preflight must precede build" }
if ($script:calls[3][1] -ne "--execute") { throw "Publish was not reached" }
'''
            script = script.replace("__PYTHON__", sys.executable.replace("'", "''"))
            script = script.replace("__DEPLOY__", str(target / "deploy.ps1").replace("'", "''"))
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                    capture_output=True, text=True, encoding="utf-8")
            if result.returncode and "FullyQualifiedErrorId : UnauthorizedAccess" in result.stderr:
                self.skipTest("System execution policy disallows script files; no policy bypass attempted")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class CopilotModelEnvironmentTests(unittest.TestCase):
    def test_anthropic_model_uses_the_foundry_messages_endpoint(self):
        values = runner.copilot_model_env(
            {"copilotModel": {"provider": "anthropic", "deployment": "claude-opus-5-5"}},
            {"FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example"},
        )

        self.assertEqual(values["COPILOT_MODEL_PROVIDER"], "anthropic")
        self.assertEqual(values["COPILOT_MODEL_ENDPOINT"], "https://example.services.ai.azure.com/anthropic")
        self.assertEqual(values["AUTOPILOT_MODEL_DEPLOYMENT"], "claude-opus-5-5")

    def test_azure_model_keeps_the_existing_project_endpoint_behavior(self):
        values = runner.copilot_model_env(
            {"copilotModel": {"provider": "azure", "deployment": "gpt-chat"}},
            {"FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example"},
        )

        self.assertEqual(values["COPILOT_MODEL_PROVIDER"], "azure")
        self.assertEqual(values["COPILOT_MODEL_ENDPOINT"], "")
        self.assertEqual(values["AUTOPILOT_MODEL_DEPLOYMENT"], "gpt-chat")
        self.assertEqual(values["AZURE_OPENAI_DEPLOYMENT"], "gpt-chat")
        self.assertEqual(values["EVALUATION_JUDGE_DEPLOYMENT"], "gpt-chat")

    def test_anthropic_requires_a_valid_foundry_project_endpoint(self):
        with self.assertRaisesRegex(ValueError, "FOUNDRY_PROJECT_ENDPOINT"):
            runner.copilot_model_env(
                {"copilotModel": {"provider": "anthropic", "deployment": "claude-opus-5-5"}},
                {},
            )


class ApprovalTests(unittest.TestCase):
    def evidence(self, root: Path, **overrides):
        published = {"agentName": "sample", "version": "2", "blueprintClientId": "blueprint",
                     "teamsAppId": "app", "titleId": "title"}
        (root / "autopilot-publication.json").write_text(json.dumps(published))
        evidence = {**published, "templateType": "Agent template", "hiredUserId": "agent-user",
                    "frontierLicenseAssigned": True, **overrides}
        (root / "autopilot-approval.json").write_text(json.dumps(evidence))

    def test_requires_same_version_and_real_template_and_license(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.evidence(root)
            self.assertEqual(runner.approval(root)["hiredUserId"], "agent-user")
            for invalid in ({"version": "1"}, {"templateType": "Agent"}, {"hiredUserId": ""},
                            {"frontierLicenseAssigned": False}):
                self.evidence(root, **invalid)
                with self.assertRaises(ValueError):
                    runner.approval(root)


class ExecutionTests(unittest.TestCase):
    def test_hub_warms_cli_auth_before_environment_schema_or_init(self):
        deploy = Mock()
        deploy.run.return_value = (True, "[]")
        deploy.load_dotenv.return_value = {}
        deploy.build_post_connection_steps.return_value = []
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            app = target / "evaluation-app"
            (app / "node_modules").mkdir(parents=True)
            (app / "power.config.json").write_text(json.dumps({"environmentId": "test-environment"}))
            env = {"ENV_ID": "test-environment", "PP_AUTH_ACCOUNT": "user@example.com",
                   "PP_AUTH_EDGE_PROFILE": "Default"}
            with patch.object(runner.importlib, "import_module", return_value=deploy):
                runner.deploy_hub(SCRIPTS.parent, target, env)
        calls = deploy.run.call_args_list
        self.assertEqual(calls[0].args[2], "Hub authentication cache")
        self.assertIn("--approve-interactive", calls[0].args[0])
        self.assertEqual(calls[1].args[2], "Hub schema")

    def test_explicit_answer_overrides_stale_switch_but_preserves_other_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / ".env"
            path.write_text("EXTERNAL_EMAIL_ENABLED=true\nUNRELATED=keep\n", encoding="utf-8")
            runner.apply_decision_env(path, {"EXTERNAL_EMAIL_ENABLED": "false"})
            self.assertEqual(scaffold.load_dotenv(path),
                             {"EXTERNAL_EMAIL_ENABLED": "false", "UNRELATED": "keep"})

    def test_shared_hub_inventory_reuses_one_exact_match(self):
        payload = [{"name": "existing", "properties": {"displayName": "AI Hub"}},
                   {"name": "another", "properties": {"displayName": "Other App"}}]
        self.assertEqual(runner.select_hub(payload, "AI Hub", ""), "existing")
        self.assertEqual(runner.select_hub({"value": payload}, "Unused", "existing"), "existing")
        self.assertEqual(runner.select_hub([], "AI Hub", ""), "")
        for invalid in ({}, [{"name": "missing display name"}], payload + payload):
            with self.assertRaises(ValueError):
                runner.select_hub(invalid, "AI Hub", "")

    def test_default_runs_through_publish_then_stops_for_real_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "agent"
            decision_file = Path(temporary) / "answers.json"
            decision_file.write_text(json.dumps(answers()), encoding="utf-8")
            with (patch.object(sys, "argv", ["run_first_stage.py", "--target", str(target),
                                            "--decisions", str(decision_file)]),
                  patch.object(runner.importlib, "import_module", return_value=scaffold),
                  patch.object(scaffold, "scaffold"),
                  patch.object(scaffold, "skills_root", return_value=target / "skills"),
                  patch.object(scaffold, "install_skills"),
                  patch.object(runner, "apply_decision_env") as apply,
                  patch.object(runner, "deploy_hub"),
                  patch.object(runner.subprocess, "run", return_value=Mock(returncode=0)) as execute):
                self.assertEqual(runner.main(), 2)
            commands = [call.args[0] for call in execute.call_args_list]
            self.assertTrue(commands[0][1].endswith("provision_foundry.py"))
            self.assertIn("--execute", commands[0])
            self.assertTrue(commands[1][1].endswith("prepare_first_stage.py"))
            self.assertIn("--check", commands[2])
            self.assertIn("-File", commands[3])
            self.assertIn("--new-foundation", commands[1])
            self.assertNotIn("-ReuseFoundry", commands[3])
            state = json.loads((target / "first-stage-state.json").read_text())
            self.assertEqual(state["status"], "awaiting-approval-and-hire")
            self.assertNotEqual(state["status"], "passed")

    def test_existing_group_choice_and_model_arguments_reach_provision_and_prepare(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = (Path(temporary) / "agent").resolve()
            decision_file = Path(temporary) / "answers.json"
            decision_file.write_text(json.dumps(answers(
                resourceGroup={"mode": "existing", "name": "confirmed-rg"})), encoding="utf-8")
            with (patch.object(sys, "argv", ["run_first_stage.py", "--target", str(target),
                                            "--decisions", str(decision_file), "--model", "selected",
                                            "--model-version", "selected-version", "--model-sku", "GlobalStandard"]),
                  patch.object(runner.importlib, "import_module", return_value=scaffold),
                  patch.object(scaffold, "scaffold"), patch.object(scaffold, "install_skills"),
                  patch.object(scaffold, "skills_root", return_value=target / "skills"),
                  patch.object(runner, "apply_decision_env") as apply,
                  patch.object(runner, "deploy_hub"),
                  patch.object(runner.subprocess, "run", return_value=Mock(returncode=0)) as execute):
                self.assertEqual(runner.main(), 2)
            apply.assert_any_call(target / ".env", {"AZURE_RESOURCE_GROUP_MODE": "existing",
                                                    "AZURE_RESOURCE_GROUP": "confirmed-rg"})
            command = execute.call_args_list[1].args[0]
            self.assertIn("--new-foundation", command)
            self.assertEqual(command[-6:], ["--model", "selected", "--model-version", "selected-version",
                                           "--model-sku", "GlobalStandard"])

    def test_explicit_existing_foundry_project_is_discovered_not_provisioned(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = (Path(temporary) / "agent").resolve()
            decision_file = Path(temporary) / "answers.json"
            decision_file.write_text(json.dumps(answers(
                resourceGroup={"mode": "existing", "name": "existing-foundry-rg"},
                foundryProject={
                    "mode": "existing",
                    "account": "existing-foundry-account",
                    "project": "existing-foundry-project",
                    "location": "supportedregion",
                },
            )), encoding="utf-8")
            with (patch.object(sys, "argv", ["run_first_stage.py", "--target", str(target),
                                            "--decisions", str(decision_file)]),
                  patch.object(runner.importlib, "import_module", return_value=scaffold),
                  patch.object(scaffold, "scaffold"), patch.object(scaffold, "install_skills"),
                  patch.object(scaffold, "skills_root", return_value=target / "skills"),
                  patch.object(runner, "apply_decision_env") as apply,
                  patch.object(runner, "deploy_hub"),
                  patch.object(runner.subprocess, "run", return_value=Mock(returncode=0)) as execute):
                self.assertEqual(runner.main(), 2)

            scripts = [Path(call.args[0][1]).name for call in execute.call_args_list
                       if len(call.args[0]) > 1 and call.args[0][1].endswith(".py")]
            self.assertIn("discover_foundry_context.py", scripts)
            self.assertNotIn("provision_foundry.py", scripts)
            prepare = next(call.args[0] for call in execute.call_args_list
                           if len(call.args[0]) > 1
                           and call.args[0][1].endswith("prepare_first_stage.py"))
            self.assertNotIn("--new-foundation", prepare)
            self.assertTrue(any(
                call.args[1].get("FOUNDRY_PROJECT_REUSE") == "true"
                for call in apply.call_args_list
                if len(call.args) > 1
                and isinstance(call.args[1], dict)
            ))

    def test_generated_profile_image_runs_after_image_deployment(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = (Path(temporary) / "agent").resolve()
            decision_file = Path(temporary) / "answers.json"
            decision_file.write_text(json.dumps(answers(
                imageGenerationEnabled=True,
                profileImage={"mode": "generate", "prompt": "A genderless fairy"},
            )), encoding="utf-8")
            with (patch.object(sys, "argv", ["run_first_stage.py", "--target", str(target),
                                            "--decisions", str(decision_file)]),
                  patch.object(runner.importlib, "import_module", return_value=scaffold),
                  patch.object(scaffold, "scaffold"), patch.object(scaffold, "install_skills"),
                  patch.object(scaffold, "skills_root", return_value=target / "skills"),
                  patch.object(runner, "apply_decision_env"),
                  patch.object(runner, "deploy_hub"),
                  patch.object(runner.subprocess, "run", return_value=Mock(returncode=0)) as execute):
                self.assertEqual(runner.main(), 2)

            scripts = [Path(call.args[0][1]).name for call in execute.call_args_list
                       if len(call.args[0]) > 1 and call.args[0][1].endswith(".py")]
            self.assertLess(
                scripts.index("provision_image_model.py"),
                scripts.index("generate_profile_image.py"),
            )

    def test_plan_has_no_cloud_or_filesystem_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "agent"
            decision_file = Path(temporary) / "answers.json"
            decision_file.write_text(json.dumps(answers()), encoding="utf-8")
            with (patch.object(sys, "argv", ["run_first_stage.py", "--target", str(target),
                                            "--decisions", str(decision_file), "--plan"]),
                  patch.object(runner.subprocess, "run") as execute):
                self.assertEqual(runner.main(), 0)
                execute.assert_not_called()
                self.assertFalse(target.exists())


class AcceptanceTests(unittest.TestCase):
    def test_does_not_accept_a_progress_message_as_final_answer(self):
        env = {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
               "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}
        test = acceptance.Acceptance(env, Mock(), timeout=1, poll=0)
        test.collection = Mock(return_value=[
            {"id": "ack", "from": {"user": {"id": "agent"}}, "createdDateTime": "2026-10-26",
             "body": {"content": "Working on it"}},
            {"id": "human", "from": {"user": {"id": "owner"}}, "createdDateTime": "2026-10-26",
             "body": {"content": "<p>The final answer</p>"}},
            {"id": "final", "from": {"user": {"id": "agent"}}, "createdDateTime": "2026-10-26",
             "body": {"content": "<p>The <strong>final</strong> answer</p>"}},
        ])
        self.assertEqual(test.wait_reply({"sample_response": "The **final** answer"}, "2026-10-25")["id"], "final")

    def test_tools_and_this_runs_query_are_required(self):
        turn = {"sample_response": "Completed", "sample_query": "run-123",
                "sample_toolcalls": '[{"name":"skill"},{"name":"deliver_file"}]'}
        case = {"id": "document", "tools": ["skill", "deliver_file|upload"]}
        acceptance.assert_case(case, turn, "sample", "run-123")
        with self.assertRaises(ValueError):
            acceptance.assert_case(case, turn, "sample", "old-run")
        with self.assertRaises(ValueError):
            acceptance.assert_case(case, {**turn, "sample_toolcalls": "[]"}, "sample", "run-123")

    def test_html_is_an_actual_marked_artifact_not_a_link_or_plain_text(self):
        content = ('<html><head><meta name="viewport" content="width=device-width"><style>'
                   'body { margin: 2rem }</style></head><body><h1>run-123</h1><table></table>'
                   '<a href="https://example.com">Source</a></body></html>')
        acceptance.assert_html(content, "run-123")
        for invalid in ("<html>run-123</html>", content.replace("run-123", "old-run"),
                        content + "<script>alert(1)</script>"):
            with self.assertRaises(ValueError):
                acceptance.assert_html(invalid, "run-123")

    def test_cross_origin_paging_never_sends_auth_elsewhere(self):
        env = {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
               "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}
        test = acceptance.Acceptance(env, Mock(), timeout=1, poll=0)
        test.request = Mock(return_value={"value": [], "@odata.nextLink": "https://other.example.com/page"})
        with self.assertRaises(ValueError):
            test.collection(test.graph, "https://graph.microsoft.com/v1.0/me/chats")
        self.assertEqual(test.request.call_count, 1)

    def test_meeting_refusal_with_a_tool_call_is_not_success(self):
        turn = {"sample_query": "run", "sample_response": "予定表を参照できません",
                "sample_toolcalls": '[{"name":"Calendar"}]'}
        with self.assertRaises(ValueError):
            acceptance.assert_case({"id": "workiq-calendar", "tools": ["Calendar"]}, turn, "sample", "run")

    def test_meeting_requires_a_real_invitation_and_cancellation(self):
        env = {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
               "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
               "AGENT_OWNER_UPN": "owner@example.com", "AGENT_UPN": "agent@example.com"}
        test = acceptance.Acceptance(env, Mock(), timeout=1, poll=0)
        test.case = Mock()
        test.collection = Mock(return_value=[{
            "id": "event-id", "organizer": {"emailAddress": {"address": "agent@example.com"}},
            "start": {"dateTime": "2026-10-27T09:00:00"}, "end": {"dateTime": "2026-10-27T09:30:00"},
            "attendees": [{"emailAddress": {"address": "owner@example.com"}}],
        }])
        response = Mock(status_code=200)
        response.json.return_value = {"isCancelled": True}
        test.graph.get.return_value = response
        test.meeting(test.run_id + "-meeting")
        self.assertEqual(test.case.call_count, 2)
        self.assertIn("meeting-cancel", test.case.call_args.args[0]["id"])
        test.collection.return_value[0]["organizer"]["emailAddress"]["address"] = "someone@example.com"
        with self.assertRaises(ValueError):
            test.meeting(test.run_id + "-meeting")

    def test_failed_case_keeps_a_non_green_persistent_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "regression").mkdir()
            source = SCRIPTS.parent / "templates" / "regression" / "first-stage.json"
            (root / "regression" / "first-stage.json").write_bytes(source.read_bytes())
            (root / "first-stage.local.json").write_text(json.dumps({"skillRoot": str(SCRIPTS.parent)}))
            with patch.object(sys, "argv", ["test_first_stage.py", "--target", str(root), "--execute"]):
                self.assertEqual(acceptance.main(), 2)
            report = json.loads((root / "regression" / "first-stage-results.json").read_text())
            self.assertEqual(report["status"], "unmeasured")
            self.assertIn("error", report)


class PresenceTests(unittest.TestCase):
    def module(self):
        path = SCRIPTS.parent / "templates" / "foundry-autopilot" / "__PKG__" / "presence.py"
        spec = importlib.util.spec_from_file_location("first_stage_presence", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_presence_session_uses_the_authenticated_application_id(self):
        module = self.module()
        payload = base64.urlsafe_b64encode(json.dumps({"azp": "app-id"}).encode()).decode().rstrip("=")
        self.assertEqual(module.application_id(f"header.{payload}.signature"), "app-id")

    def test_presence_cannot_change_a_humans_status(self):
        module = self.module()

        class Response:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            def raise_for_status(self):
                pass

            async def json(self):
                return {"id": "human"}

        class Session(Response):
            def get(self, *args):
                return Response()

            def post(self, *args, **kwargs):
                raise AssertionError("Must never change a human user's presence")

        with patch.object(module.aiohttp, "ClientSession", return_value=Session()):
            with self.assertRaises(ValueError):
                asyncio.run(module.refresh("not-inspected-for-a-human"))


if __name__ == "__main__":
    unittest.main()
