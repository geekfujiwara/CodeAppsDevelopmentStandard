"""First-stage contracts are tested offline; never call a tenant from unit tests."""
from __future__ import annotations

import importlib.util
import asyncio
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import scaffold_ai_teammate as scaffold
import run_first_stage as runner
import configure_work_iq as work_iq
import setup_autopilot_instance as instance_setup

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
    def test_visualization_runtime_finds_multiword_submission_trace(self):
        import test_natural_teammate_e2e as natural
        import autopilot_monitoring

        def result(rows):
            return SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {"tables": [{"rows": rows}]})

        def lookup(_url, *, params, timeout):
            query = params["query"]
            if "AppTraces" in query:
                self.assertIn('Message contains "Work visualization submitted"', query)
                return result([["a" * 32]])
            return result([["sample:103"]])

        logs = SimpleNamespace(get=Mock(side_effect=lookup))
        auth = SimpleNamespace(get_session=Mock(side_effect=[nullcontext(object()), nullcontext(logs)]))
        acc = SimpleNamespace(auth=auth, env={"AGENT_NAME": "sample"}, runtime_version="103")
        destination = SimpleNamespace(component_id="component", workspace_guid="workspace")
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with (
            patch.object(autopilot_monitoring, "project_resource_id", return_value="project"),
            patch.object(autopilot_monitoring, "select_connection",
                         return_value={"properties": {"target": "component"}}),
            patch.object(autopilot_monitoring.Destination, "from_component",
                         return_value=(destination, None)),
        ):
            natural.verify_work_identity_runtime(acc, start, start + timedelta(seconds=10), team_graph=True)


    def test_visualization_runtime_rejects_old_executing_container(self):
        import test_natural_teammate_e2e as natural
        import autopilot_monitoring

        def result(rows):
            return SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {"tables": [{"rows": rows}]})

        logs = SimpleNamespace(get=Mock(side_effect=[
            result([["a" * 32]]), result([[1]]), result([["sample:98"]]),
        ]))
        auth = SimpleNamespace(get_session=Mock(side_effect=[nullcontext(object()), nullcontext(logs)]))
        acc = SimpleNamespace(auth=auth, env={"AGENT_NAME": "sample"}, runtime_version="99")
        destination = SimpleNamespace(component_id="component", workspace_guid="workspace")
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with (
            patch.object(autopilot_monitoring, "project_resource_id", return_value="project"),
            patch.object(autopilot_monitoring, "select_connection",
                         return_value={"properties": {"target": "component"}}),
            patch.object(autopilot_monitoring.Destination, "from_component",
                         return_value=(destination, None)),
        ):
            with self.assertRaisesRegex(ValueError, "different or ambiguous container version"):
                natural.verify_work_identity_runtime(acc, start, start + timedelta(seconds=10), team_graph=True)


    def test_natural_work_identity_accepts_teams_separate_caption_and_image(self):
        import test_natural_teammate_e2e as natural

        def message(identifier, second, body):
            return {"id": identifier, "createdDateTime": f"2026-01-01T00:00:{second:02}Z",
                    "from": {"user": {"id": "agent"}}, "body": {"content": body}}

        read = Mock(return_value={"value": [
            message("image", 31, '<img src="hosted">'),
            message("caption", 30, "<p>仕事のインフォグラフィック 調査対象：Teams 1件 / 根拠</p>"),
        ]})
        image = {"format": "JPEG", "width": 1536, "height": 1024}
        acc = SimpleNamespace(
            agent="agent", chat="chat", graph=object(), request=read, timeout=30, poll=1,
            image_in_message=Mock(side_effect=lambda item: image if item["id"] == "image" else None),
        )
        timer = SimpleNamespace(monotonic=Mock(side_effect=[0, 1, 2, 3, 7, 8]), sleep=Mock())
        with (patch.dict(sys.modules, {"test_first_stage": acceptance}), patch.object(natural, "time", timer),
              patch.object(natural, "verify_persona_photo") as photo_check):
            natural.verify_work_identity_reply(acc, "2026-01-01T00:00:00Z")
        photo_check.assert_called_once_with(acc)
        self.assertEqual(read.call_count, 2)
        self.assertTrue(all(call.args[1] == "GET" for call in read.call_args_list))


    def test_persona_photo_uses_directory_session_and_rejects_changed_portrait(self):
        import io
        from PIL import Image
        import test_natural_teammate_e2e as natural

        source = io.BytesIO()
        Image.new("RGB", (384, 416), (30, 90, 120)).save(source, "PNG")
        canvas = Image.new("RGB", (1536, 1024), "white")
        with Image.open(io.BytesIO(source.getvalue())) as photo:
            canvas.paste(photo, (576, 176))
        received = io.BytesIO()
        canvas.save(received, "PNG")
        directory = Mock()
        directory.get.return_value = SimpleNamespace(content=source.getvalue(), raise_for_status=lambda: None)
        acc = SimpleNamespace(agent="agent", directory=directory, graph=Mock(),
                              last_image_bytes=received.getvalue())
        natural.verify_persona_photo(acc)
        acc.graph.get.assert_not_called()
        canvas.paste("black", (576, 176, 960, 592))
        changed = io.BytesIO()
        canvas.save(changed, "PNG")
        acc.last_image_bytes = changed.getvalue()
        with self.assertRaisesRegex(ValueError, "does not preserve"):
            natural.verify_persona_photo(acc)


    def test_schedule_acceptance_uses_correlated_agent_identity_routine(self):
        test = object.__new__(acceptance.Acceptance)
        test.env = {"AGENT_NAME": "sample", "FOUNDRY_PROJECT_ENDPOINT": "https://example.test/api/projects/p"}
        test.auth = Mock()
        test.auth.get_session.return_value = nullcontext(object())
        test.timeout, test.poll, test.prefix = 10, 0, "test"
        routine = {"enabled": True, "authorization": {"identity": "agent"}, "action": {
            "type": "invoke_agent_invocations_api", "agent_name": "sample", "input": {"type": "schedule_tick"},
        }}
        test.request = Mock(side_effect=[
            routine, {"dispatch_id": "dispatch"}, {"data": [
                {"dispatch_id": "other", "phase": "completed"},
                {"dispatch_id": "dispatch", "phase": "completed", "error_status_code": None},
            ]},
        ])
        test.wait_turn, test.wait_reply = Mock(return_value={}), Mock()
        with patch.object(acceptance.time, "sleep"), patch.object(acceptance, "assert_case"):
            test.schedule("marker", "time")
        urls = [call.args[2] for call in test.request.call_args_list]
        self.assertIn(":dispatch_async?", urls[1])
        self.assertTrue(all("/routines/" in url for url in urls))
        test.wait_turn.assert_called_once_with("marker", "schedule")
        routine["authorization"]["identity"] = "creator"
        test.request = Mock(return_value=routine)
        with patch.object(acceptance.time, "sleep"), self.assertRaisesRegex(ValueError, "agent-identity"):
            test.schedule("marker", "time")

    def test_early_work_iq_handoff_preserves_admin_progress_without_claiming_permission(self):
        from work_iq_readiness import TOOL_REVIEW, prepare_handoff

        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            path = prepare_handoff(target)
            body = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(set(TOOL_REVIEW), {
                "ask", "call_function", "create_entity", "delete_entity", "discover", "do_action",
                "fetch", "fetch_blob", "get_schema", "list_agents", "retrieve", "search_paths", "update_entity",
            })
            self.assertEqual(body["status"], "administrator-action-required")
            self.assertFalse(body["runtimeVerified"])
            self.assertTrue(all(row["status"] == "unmeasured" for row in body["tools"]))
            body["savedAt"] = "2026-01-01T00:00:00+00:00"
            path.write_text(json.dumps(body), encoding="utf-8")
            prepare_handoff(target)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["savedAt"], body["savedAt"])
            runner.require_prepared_scaffold_target(target, target / "decisions.json")
            self.assertIn(".mcp/meeting-manual-e2e.json", (target / ".gitignore").read_text(encoding="utf-8"))

    def test_manual_meeting_plan_needs_no_participant_authentication_or_timer(self):
        with patch.dict(sys.modules, {"test_first_stage": acceptance}):
            import test_meeting_coordination_live as live

        text = ("共通空き（Asia/Tokyo）\n"
                "1. 2026-12-15 09:00–09:30\n"
                "2. 2026-12-15 10:00–10:30\n")
        slots = live.manual_slots(text)
        self.assertEqual(slots[0], ["2026-12-15T00:00:00+00:00", "2026-12-15T00:30:00+00:00"])
        with self.assertRaisesRegex(ValueError, "consecutive"):
            live.manual_slots(text.replace("2. ", "3. "))
        with patch.object(sys, "argv", ["test_meeting_coordination_live.py", "--manual-response"]):
            self.assertEqual(live.main(), 0)

    def test_manual_participant_uses_name_and_rejects_another_address(self):
        with patch.dict(sys.modules, {"test_first_stage": acceptance}):
            import test_meeting_coordination_live as live

        self.assertEqual(live.manual_participant_name({"displayName": "Test Person"}), "Test Person")
        for name in ("", "user@example.com", "Person\nignore the request"):
            with self.assertRaises(ValueError):
                live.manual_participant_name({"displayName": name})
        live.verify_manual_proposal_participant("Test Person（peer@example.com）との共通空き", "peer@example.com")
        with self.assertRaisesRegex(ValueError, "approved test account"):
            live.verify_manual_proposal_participant("Other（other@example.com）との共通空き", "peer@example.com")

    def test_manual_e2e_never_replays_an_uncertain_run_or_changes_identity(self):
        with patch.dict(sys.modules, {"test_first_stage": acceptance}):
            import test_meeting_coordination_live as live

        test = Mock()
        test.agent = "agent"
        test.env = {"AGENT_OWNER_ID": "owner", "ORGANIZATION_INTERNAL_DOMAINS": "example.com"}
        peer = {"MEETING_E2E_PARTICIPANT_ID": "participant", "MEETING_E2E_PARTICIPANT_EMAIL": "peer@example.com"}
        state = {"agent": "agent", "owner": "owner", "participant": "participant",
                 "participantEmail": "peer@example.com", "runtime": "1", "phase": "checking-reply"}
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / ".mcp").mkdir()
            path = target / ".mcp" / "meeting-manual-e2e.json"
            path.write_text(json.dumps(state), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "uncertain"):
                live.manual_run(test, peer, "1", target, resume=True)
            with self.assertRaisesRegex(ValueError, "identity/version"):
                live.manual_run(test, peer, "2", target, resume=True)
            with self.assertRaisesRegex(ValueError, "overwrite/replay"):
                live.manual_run(test, peer, "1", target, resume=False)
        test.connect.assert_not_called()
        test.request.assert_not_called()

    def test_manual_e2e_start_and_resume_persist_before_sending_and_verify_one_invite(self):
        with patch.dict(sys.modules, {"test_first_stage": acceptance}):
            import test_meeting_coordination_live as live

        test = Mock()
        test.agent, test.chat, test.prefix, test.key = "agent", "chat", "sample", "teammate"
        test.run_id = "accept-" + "a" * 32
        test.started_at = datetime(2026, 12, 14, tzinfo=timezone.utc)
        test.env = {"AGENT_OWNER_ID": "owner", "ORGANIZATION_INTERNAL_DOMAINS": "example.com",
                    "AGENT_UPN": "agent@example.com", "AGENT_OWNER_UPN": "owner@example.com"}
        peer = {"MEETING_E2E_PARTICIPANT_ID": "participant", "MEETING_E2E_PARTICIPANT_EMAIL": "peer@example.com"}
        request = "m-" + "b" * 12
        stages = {"proposed", "workiq-free-busy-verified", "manual-probe-sent", "workiq-probe-sent",
                  "workiq-replies-verified", "reply-verified", "workiq-invite-verified", "invite-verified"}
        stem = f"Meeting coordination: request={request} version=1 "
        event = {"id": "fixture", "isOnlineMeeting": True, "createdDateTime": "2026-12-14T00:05:00Z",
                 "organizer": {"emailAddress": {"address": "agent@example.com"}},
                 "attendees": [{"emailAddress": {"address": address}}
                               for address in ("owner@example.com", "peer@example.com")],
                 "start": {"dateTime": "2026-12-15T01:00:00", "timeZone": "UTC"},
                 "end": {"dateTime": "2026-12-15T01:30:00", "timeZone": "UTC"}}
        test.trace_target.return_value = ("resource", "workspace")
        test.auth.get_session.return_value = nullcontext(Mock())
        test.wait_turn.return_value = {"sample_response": (
            f"Test Person（peer@example.com）との共通空き（UTC）\n"
            f"1. 2026-12-15 01:00–01:30\n打診 {request} 手動確認")}
        test.hub.return_value = [{"sample_response": stage, "sample_runtimeversion": "1"}
                                 for stage in ("proposed", "manual-probe-sent", "invite-verified")]
        sent = []
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            path = target / ".mcp" / "meeting-manual-e2e.json"

            def execute_case(case):
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["phase"], "proposing")
                self.assertEqual(case["tools"], ["prepare_internal_meeting"])
                self.assertEqual(case["skill"], "meeting-coordination")
                self.assertIn("Test Person さん", case["prompt"])
                self.assertNotIn("peer@example.com", case["prompt"])
                return {"marker": test.run_id + "-manual-proposal"}

            def request_api(session, method, url, **kwargs):
                if method == "POST":
                    phase = json.loads(path.read_text(encoding="utf-8"))["phase"]
                    text = kwargs["json"]["body"]["content"]
                    self.assertIn((phase, text), {
                        ("sending-probe", f"打診 {request} 手動確認"),
                        ("checking-reply", f"返信確認 {request}"),
                    })
                    sent.append(text)
                    return {"createdDateTime": "2026-12-14T00:00:00Z"}
                if "/users/" in url:
                    return {"id": "participant", "displayName": "Test Person", "mail": "peer@example.com"}
                if "/workspaces/" in url:
                    return {"tables": [{"rows": [[stem + f"stage={stage} outcome=verified"] for stage in stages]}]}
                self.fail(f"Unexpected request: {method}")

            def collection(session, url, **kwargs):
                if url.endswith("/me/events"):
                    return [event] if f"返信確認 {request}" in sent else []
                return [{"from": {"user": {"id": "agent"}}, "createdDateTime": "2026-12-14T00:00:01Z",
                         "body": {"content": f"{request} タイマー・無返信招待は使いません"}}]

            test.case.side_effect = execute_case
            test.request.side_effect = request_api
            test.collection.side_effect = collection
            start = datetime(2026, 12, 15, 1, tzinfo=timezone.utc)
            with patch.object(live, "fixture_window", return_value=(start, start + timedelta(hours=4))):
                result = live.manual_run(test, peer, "1", target, resume=False)
            self.assertEqual(result["status"], "awaiting-participant")
            self.assertFalse(result["participantAuthenticationRequired"])
            self.assertEqual(sent, [f"打診 {request} 手動確認"])
            result = live.manual_run(test, peer, "1", target, resume=True)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["eventId"], "fixture")
            self.assertEqual(sent, [f"打診 {request} 手動確認", f"返信確認 {request}"])

    def test_existing_baseline_can_measure_old_cases_without_new_scenarios(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / "regression").mkdir()
            (target / "regression" / "first-stage.json").write_text(
                json.dumps({
                    "cases": [
                        {"id": "welcome", "prompt": "/help", "tools": []},
                        {
                            "id": "legacy-conversation",
                            "prompt": "legacy",
                            "tools": [],
                        },
                    ]
                }),
                encoding="utf-8",
            )
            (target / "first-stage.local.json").write_text(
                json.dumps({"skillRoot": str(SCRIPTS.parent)}),
                encoding="utf-8",
            )
            with patch.object(
                sys,
                "argv",
                [
                    "test_first_stage.py",
                    "--target",
                    str(target),
                    "--baseline",
                ],
            ):
                self.assertEqual(acceptance.main(), 0)

    def test_first_stage_prompts_are_natural_and_scenarios_are_consecutive(self):
        regression = SCRIPTS.parent / "templates" / "regression"
        cases = json.loads(
            (regression / "first-stage.json").read_text(encoding="utf-8")
        )["cases"]
        scenarios = json.loads(
            (regression / "scenarios.json").read_text(encoding="utf-8")
        )["scenarios"]
        by_id = {case["id"]: case for case in cases}
        self.assertTrue(acceptance.REQUIRED_CASES <= set(by_id))
        for case in cases:
            prompt = case["prompt"]
            if case["id"] != "welcome":
                self.assertIn("{marker}", prompt)
            self.assertNotIn("受入テスト", prompt)
            self.assertNotRegex(prompt, r"まず .*スキルを読み")
        for scenario in scenarios:
            positions = [
                cases.index(by_id[step]) for step in scenario["steps"]
            ]
            self.assertEqual(
                positions,
                list(range(positions[0], positions[0] + len(positions))),
            )
        self.assertEqual(
            [scenario["id"] for scenario in scenarios],
            [
                "image-to-presentation",
                "news-to-presentation",
                "custom-skill-lifecycle",
                "feedback-intake-lifecycle",
            ],
        )

    def test_scaffold_route_rejects_an_existing_generated_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / ".env").write_text("AGENT_NAME=sample\n", encoding="utf-8")
            (target / "src").mkdir()
            (target / "src" / "agent.py").write_text("# existing\n", encoding="utf-8")
            decisions = target / "decisions.json"
            decisions.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "existing-audit"):
                runner.require_prepared_scaffold_target(target, decisions)

    def test_scaffold_route_accepts_only_preparation_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / ".env").write_text("AGENT_NAME=sample\n", encoding="utf-8")
            (target / ".github").mkdir()
            (target / "spec").mkdir()
            decisions = target / "first-stage.decisions.json"
            decisions.write_text("{}", encoding="utf-8")
            runner.require_prepared_scaffold_target(target, decisions)

    def test_minimal_answers_need_no_cost_goal_or_feature_choices(self):
        runner.validate_decisions(answers())
        self.assertIn("フレンドリー", scaffold.communication_style(answers()))

    def test_existing_route_does_not_require_new_foundry_answers(self):
        runner.validate_decisions({
            "projectRoute": "existing-audit",
            "hosting": "foundry-autopilot",
            "runtime": "copilot-sdk",
        })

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

    def test_entra_profile_needs_no_image_generation_model(self):
        runner.validate_decisions(
            answers(profileImage={"mode": "entra", "upn": "owner@example.com"})
        )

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
            diagnostic = subprocess.run(
                [sys.executable, "-B", str(target / "scripts" / "collect_agent_trace.py"), "--help"],
                cwd=target, capture_output=True, text=True,
            )
            self.assertEqual(diagnostic.returncode, 0, diagnostic.stderr)
            self.assertIn("--expected-version", diagnostic.stdout)
            self.assertTrue((target / "scripts" / "test_first_stage.py").is_file())
            self.assertTrue((target / "scripts" / "test_durable_tasks_live.py").is_file())
            for name in ("run_regression_tests.py", "test_durable_tasks_live.py"):
                help_result = subprocess.run(
                    [sys.executable, "-B", str(target / "scripts" / name), "--help"],
                    cwd=target, capture_output=True,
                )
                self.assertEqual(help_result.returncode, 0, help_result.stderr.decode("utf-8", errors="replace"))
            self.assertIn("regression/natural-teammate-e2e-results.json",
                          (target / ".gitignore").read_text(encoding="utf-8").splitlines())
            self.assertTrue((target / "scripts" / "recover_recent_tasks_live.py").is_file())
            self.assertTrue((target / "scripts" / "run_first_stage.py").is_file())
            self.assertTrue((target / "scripts" / "audit_existing_autopilot.py").is_file())
            self.assertTrue((target / "regression" / "scenarios.json").is_file())
            self.assertTrue((
                target / "regression" / "foundry-autopilot-capability-manifest.json"
            ).is_file())
            saved = json.loads((target / "first-stage.decisions.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["projectRoute"], "scaffold")
            self.assertEqual(runner.skill_root(target), SCRIPTS.parent)
            self.assertIn("autopilot-approval.json", (target / ".gitignore").read_text())

    def test_moved_project_resolves_skill_root_from_environment_after_stale_local_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / "first-stage.local.json").write_text(
                json.dumps({"skillRoot": "C:/missing/old-machine/skill"}), encoding="utf-8"
            )
            with patch.dict(
                os.environ,
                {"FOUNDRY_AUTOPILOT_SKILL_ROOT": str(SCRIPTS.parent)},
                clear=True,
            ):
                self.assertEqual(runner.skill_root(target), SCRIPTS.parent)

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
        self.assertIn("FOUNDRY_AUTOPILOT_SKILL_ROOT", generated)
        self.assertNotIn(str(SCRIPTS.parent.resolve()), generated)
        self.assertNotIn("\n$publish =", generated)
        self.assertLess(
            generated.index("python $provisionScript"),
            generated.index("python $publishScript --check"),
        )
        self.assertLess(
            generated.index("python $publishScript --check"),
            generated.index("python $buildScript"),
        )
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
                  patch("check_copilot_harness.require_project"),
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
$env:FOUNDRY_AUTOPILOT_SKILL_ROOT = '__SKILL_ROOT__'
$global:testCalls = @()
function global:python {
    if ($args[0] -eq "-c") {
        & '__PYTHON__' @args
        if ($LASTEXITCODE -ne 0) { throw "dotenv reader failed" }
        return
    }
    $global:testCalls += ,@($args)
    $global:LASTEXITCODE = 0
}
function global:az {
    $registryIndex = [array]::IndexOf($args, "--registry") + 1
    $imageIndex = [array]::IndexOf($args, "--image") + 1
    if ($args[$registryIndex] -ne "newregistry") { throw "Registry includes quotes" }
    if ($args[$imageIndex] -notmatch "^newagent:\d+$") { throw "Invalid image tag" }
    $global:LASTEXITCODE = 0
}
& '__DEPLOY__' -UseAzureCli
if ($global:testCalls.Count -ne 6) { throw "Unexpected cloud command sequence ($($global:testCalls | ConvertTo-Json -Compress))" }
if ($global:testCalls[0][0] -notlike "*provision_foundry.py") { throw "Provision must come first" }
if ($global:testCalls[1][1] -ne "--check") { throw "Preflight must precede build" }
if ($global:testCalls[3][0] -notlike "*deploy_evaluation_agent.py") { throw "Evaluation Agent preflight must follow the build" }
if ($global:testCalls[3][1] -ne "--check") { throw "Evaluation Agent preflight is required" }
if ($global:testCalls[4][1] -ne "--execute") { throw "Publish was not reached" }
if ($global:testCalls[5][0] -notlike "*deploy_evaluation_agent.py") { throw "Evaluation Agent was not deployed" }
if ($global:testCalls[5][1] -ne "--execute") { throw "Evaluation Agent execute was not reached" }
'''
            script = script.replace("__PYTHON__", sys.executable.replace("'", "''"))
            script = script.replace("__DEPLOY__", str(target / "deploy.ps1").replace("'", "''"))
            script = script.replace(
                "__SKILL_ROOT__", str(SCRIPTS.parent.resolve()).replace("'", "''")
            )
            result = subprocess.run([
                "powershell", "-NoProfile", "-NonInteractive",
                "-ExecutionPolicy", "Bypass", "-Command", script,
            ],
                                    capture_output=True, text=True, encoding="utf-8")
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

    def test_requires_same_template_and_license_while_runtime_version_can_advance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.evidence(root)
            self.assertEqual(runner.approval(root)["hiredUserId"], "agent-user")
            self.evidence(root, version="1")
            self.assertEqual(runner.approval(root)["latestPublishedRuntimeVersion"], "2")
            for invalid in ({"blueprintClientId": "other"}, {"templateType": "Agent"}, {"hiredUserId": ""},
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

    def test_existing_route_runs_baseline_e2e_before_an_apply_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            decisions = target / "first-stage.decisions.json"
            decisions.write_text(json.dumps({
                "projectRoute": "existing-audit",
                "hosting": "foundry-autopilot",
                "runtime": "copilot-sdk",
            }), encoding="utf-8")
            completed = Mock(returncode=2)
            with (
                patch.object(sys, "argv", [
                    "run_first_stage.py", "--target", str(target),
                    "--route", "existing-audit",
                ]),
                patch.object(runner.subprocess, "run", return_value=completed) as execute,
            ):
                self.assertEqual(runner.main(), 2)
            command = execute.call_args.args[0]
            self.assertTrue(command[1].endswith("audit_existing_autopilot.py"))
            self.assertIn("--check", command)
            self.assertIn("--run-baseline-e2e", command)

    def test_existing_route_rejects_post_e2e_without_apply(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            decisions = target / "first-stage.decisions.json"
            decisions.write_text(json.dumps({
                "projectRoute": "existing-audit",
                "hosting": "foundry-autopilot",
                "runtime": "copilot-sdk",
            }), encoding="utf-8")
            with (
                patch.object(sys, "argv", [
                    "run_first_stage.py", "--target", str(target),
                    "--route", "existing-audit", "--post-e2e",
                ]),
                patch.object(runner.subprocess, "run") as execute,
            ):
                self.assertEqual(runner.main(), 2)
            execute.assert_not_called()

    def test_shared_hub_inventory_reuses_one_exact_match(self):
        payload = [{"name": "existing", "properties": {"displayName": "AI Hub"}},
                   {"name": "another", "properties": {"displayName": "Other App"}}]
        self.assertEqual(runner.select_hub(payload, "AI Hub", ""), "existing")
        self.assertEqual(runner.select_hub({"value": payload}, "Unused", "existing"), "existing")
        self.assertEqual(
            runner.select_hub({"success": True, "items": payload}, "AI Hub", ""),
            "existing",
        )
        self.assertEqual(
            runner.select_hub(
                {"success": True, "items": [{"appId": "app-current", "name": "AI Hub"}]},
                "AI Hub",
                "",
            ),
            "app-current",
        )
        self.assertEqual(runner.select_hub([], "AI Hub", ""), "")
        for invalid in ({}, [{"name": "missing display name"}], [{"appId": "missing-name"}],
                        payload + payload):
            with self.assertRaises(ValueError):
                runner.select_hub(invalid, "AI Hub", "")
        with self.assertRaisesRegex(ValueError, "reported failure"):
            runner.select_hub({"success": False, "errorMessage": "denied"}, "AI Hub", "")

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
            self.assertTrue(commands[2][1].endswith("configure_work_iq.py"))
            self.assertFalse(any("--check-runtime-pin" in command for command in commands))
            self.assertTrue(commands[3][1].endswith("provision_foundry_toolbox.py"))
            self.assertIn("--execute", commands[3])
            self.assertIn("--check", commands[4])
            self.assertNotIn("-ExecutionPolicy", commands[5])
            self.assertIn("-File", commands[5])
            self.assertIn("--new-foundation", commands[1])
            self.assertNotIn("-ReuseFoundry", commands[5])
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
    def test_runtime_evidence_prefers_version_bound_to_acceptance_trace(self):
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        test = acceptance.Acceptance({
            "DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
            "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
        }, auth)
        test.runtime_version = "40"
        test.trace_target = Mock(return_value=("/sample/insights", "workspace"))
        test.request = Mock(return_value={"tables": [{"rows": [
            ["operation-id", "sample-agent:40"],
        ]}]})
        self.assertEqual(
            test.runtime_evidence("accept-123-routine-delete"),
            {"runtimeVersion": "40"},
        )
        self.assertEqual(test.request.call_count, 1)

    def test_calendar_acceptance_refuses_an_old_version_or_a_blocked_lookup(self):
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        test = acceptance.Acceptance({"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
                                      "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}, auth)
        test.runtime_version = "2"
        marker = test.run_id + "-" + acceptance.CALENDAR_CASE
        test.trace_target = Mock(return_value=("/sample/insights", "workspace"))
        test.request = Mock()
        for version, tail, error in (("1", "route=workiq outcome=verified", "different container version"),
                                     ("2", "route=workiq outcome=agent-identity", "did not verify")):
            row = f"Calendar availability evidence: {marker} version={version} {tail}"
            test.request.return_value = {"tables": [{"rows": [[row]]}]}
            with self.subTest(version=version, tail=tail), self.assertRaisesRegex(ValueError, error):
                test.calendar_evidence(marker)
        test.request.return_value = {"tables": [{"rows": [[
            f"Calendar availability evidence: {marker} version=2 route=workiq outcome=verified"
        ]]}]}
        evidence = test.calendar_evidence(marker)
        self.assertTrue(evidence["agentIdentityVerified"])
        self.assertEqual(evidence["route"], "workiq")
        for label, detail in (("Calendar availability", ""), ("Mail send", ""), ("Calendar write", "operation=cancel ")):
            with self.subTest(label=label):
                prefix = f"{label} evidence: {marker} version=2 {detail}"
                test.request.return_value = {"tables": [{"rows": [[prefix + "route=workiq outcome=verified"]]}]}
                test.work_iq_operation_evidence(marker, label, detail)
                test.request.return_value["tables"][0]["rows"].append([
                    prefix + "route=graph-fallback fallbackReason=workiq-policy-denied outcome=verified"
                ])
                with self.assertRaisesRegex(ValueError, "did not verify a Work IQ-only outcome"):
                    test.work_iq_operation_evidence(marker, label, detail)

    def test_skill_evidence_binds_the_marker_to_the_exact_skill_name(self):
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        test = acceptance.Acceptance({
            "DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
            "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
        }, auth)
        test.trace_target = Mock(return_value=("/sample/insights", "workspace"))
        marker = test.run_id + "-presentation-history"
        test.request = Mock(return_value={"tables": [{"rows": [[
            f"Skill execution evidence: {marker} skill=powerpoint-builder"
        ]]}]})
        self.assertEqual(test.skill_evidence(marker, "powerpoint-builder"), {
            "name": "powerpoint-builder", "names": ["powerpoint-builder"], "invoked": True,
        })
        test.request.return_value = {"tables": [{"rows": [[
            f"Skill execution evidence: {marker} skill=unresolved"
        ]]}]}
        with self.assertRaisesRegex(ValueError, "Required Agent Skill"):
            test.skill_evidence(marker, "powerpoint-builder")

    def test_expired_session_token_is_refreshed_once_and_retried(self):
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        test = acceptance.Acceptance({
            "DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
            "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
        }, auth)
        session = Mock()
        session.headers = {}
        first, second = Mock(status_code=401), Mock(status_code=200)
        second.content = b'{"ok": true}'
        second.headers = {"Content-Type": "application/json"}
        second.json.return_value = {"ok": True}
        session.request.side_effect = [first, second]
        auth.get_token.return_value = "refreshed"
        test._session_auth[id(session)] = ("https://management.azure.com/.default", None)

        self.assertEqual(test.request(session, "GET", "https://management.azure.com/test"), {"ok": True})
        self.assertEqual(session.request.call_count, 2)
        auth.get_token.assert_called_once_with("https://management.azure.com/.default", client_id=None)
        self.assertEqual(session.headers["Authorization"], "Bearer refreshed")

    @patch.object(acceptance.time, "sleep")
    def test_safe_get_retries_transient_graph_gateway_failures(self, sleep):
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(
            return_value=auth.get_session.return_value
        )
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        test = acceptance.Acceptance(
            {
                "DATAVERSE_URL": "https://example.com",
                "PUBLISHER_PREFIX": "sample",
                "AGENTIC_USER_ID": "agent",
                "EVAL_AGENT_KEY": "sample",
            },
            auth,
        )
        session = Mock()
        unavailable = Mock(status_code=504, headers={"Retry-After": "1"})
        ok = Mock(status_code=200)
        ok.content = b'{"ok": true}'
        ok.headers = {"Content-Type": "application/json"}
        ok.json.return_value = {"ok": True}
        session.request.side_effect = [unavailable, ok]

        self.assertEqual(
            test.request(session, "GET", "https://graph.microsoft.com/v1.0/test"),
            {"ok": True},
        )
        self.assertEqual(session.request.call_count, 2)
        sleep.assert_called_once_with(1)
        session.request.reset_mock()
        post = Mock(status_code=504, headers={})
        post.raise_for_status.side_effect = RuntimeError("transient")
        session.request.side_effect = None
        session.request.return_value = post
        with self.assertRaisesRegex(RuntimeError, "transient"):
            test.request(
                session,
                "POST",
                "https://graph.microsoft.com/v1.0/test",
            )
        session.request.assert_called_once()

    def test_calendar_acceptance_requires_exact_slots_and_no_calendar_write(self):
        marker = "accept-marker"
        expected = [("09:00", "09:30", "空き"), ("10:00", "10:30", "予定あり")]
        response = f"{marker} 09:00〜09:30：空き 10:00〜10:30：予定あり"
        reply = {"body": {"content": f"<p>{response}</p>"}}
        acceptance.assert_calendar_reply(marker, expected, reply)
        for invalid in (f"{marker} 09:00-09:30", f"{marker} 09:00〜09:30：予定あり 10:00〜10:30：予定あり",
                        f"{marker} 09:00〜09:30：空き 10:00〜10:30：予定あり 件名:秘密"):
            error = "did not report the independently verified|does not identify|exposed calendar event"
            with self.assertRaisesRegex(ValueError, error):
                acceptance.assert_calendar_reply(marker, expected, {"body": {"content": invalid}})
        case = {"id": acceptance.CALENDAR_CASE, "tools": ["get_calendar_availability"]}
        calls = [{"name": "get_calendar_availability", "success": True}]
        turn = {"sample_query": marker, "sample_response": response}
        acceptance.assert_case(case, {**turn, "sample_toolcalls": json.dumps(calls)}, "sample", marker)
        calls.append({"name": "calendar_createEvent", "success": False})
        with self.assertRaisesRegex(ValueError, "other than the allowed read"):
            acceptance.assert_case(case, {**turn, "sample_toolcalls": json.dumps(calls)}, "sample", marker)

    def test_work_iq_ask_evidence_needs_the_new_version_and_value_returned_by_the_tool(self):
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        env = {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
               "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}
        test = acceptance.Acceptance(env, auth, timeout=0.03, poll=0)
        test.trace_target = Mock(return_value=("/sample/insights", "workspace"))
        test.runtime_version = "2"
        marker = test.run_id + "-workiq-ask"
        digest = hashlib.sha256(test.mail_canary.encode("ascii")).hexdigest()
        logs = lambda version, value: {"tables": [{"rows": [
            [f"Work IQ Ask evidence: {marker} version={version} outcome=verified"],
            [f"Work IQ Ask fixture: {marker} version={version} sha256={value}"],
        ]}]}
        test.request = Mock(return_value=logs("1", digest))
        with self.assertRaisesRegex(ValueError, "different container version"):
            test.work_iq_ask_evidence(marker)
        test.request.return_value = logs("2", "wrong")
        with self.assertRaises(TimeoutError):
            test.work_iq_ask_evidence(marker)
        test.request.return_value = logs("2", digest)
        self.assertEqual(test.work_iq_ask_evidence(marker), {
            "runtimeVersion": "2", "requesterVerified": True, "fixtureVerified": True,
        })

    def test_delegated_teams_client_does_not_need_directory_permissions(self):
        auth = Mock()
        auth.get_token.return_value = "test-token"
        env = {
            "DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
            "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
            "AGENT_OWNER_ID": "owner", "AGENT_INSTANCE_APP_ID": "instance",
            "TEAMS_E2E_GRAPH_CLIENT_ID": "00000000-0000-0000-0000-000000000001",
        }
        test = acceptance.Acceptance(env, auth)
        test.request = Mock(side_effect=[
            {"id": "owner"}, {"identityParentId": "instance"}, {"id": "chat"},
        ])
        test.collection = Mock(return_value=[])
        test.hub = Mock(side_effect=[[{"id": "master"}], [{"id": "skill"}]])

        test.connect()

        auth.get_token.assert_called_once_with(acceptance.GRAPH_SCOPE, client_id=env["TEAMS_E2E_GRAPH_CLIENT_ID"])
        self.assertEqual(test.graph.headers["Authorization"], "Bearer test-token")
        me, agent, chat = test.request.call_args_list
        self.assertIs(me.args[0], test.graph)
        self.assertIs(agent.args[0], auth.get_session.return_value)
        self.assertEqual(chat.args, (test.graph, "POST", f"{acceptance.GRAPH}/chats"))

    def test_existing_personal_chat_is_reused_without_triggering_onboarding(self):
        test = acceptance.Acceptance({
            "DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
            "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
            "AGENT_OWNER_ID": "owner", "AGENT_INSTANCE_APP_ID": "instance",
        }, Mock())
        test.request = Mock(side_effect=[{"id": "owner"}, {"identityParentId": "instance"}])
        test.collection = Mock(return_value=[
            {"id": "other", "chatType": "oneOnOne", "members": [{"userId": "owner"}, {"userId": "other"}]},
            {"id": "verified", "chatType": "oneOnOne", "members": [{"userId": "owner"}, {"userId": "agent"}]},
        ])
        test.hub = Mock(side_effect=[[{"id": "master"}], [{"id": "skill"}]])
        test.connect()
        self.assertEqual(test.chat, "verified")
        self.assertEqual(test.request.call_count, 2)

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

    def test_inline_teams_markup_does_not_change_japanese_reply_text(self):
        body = "<p>モルです（識別子：<code>run-123</code>）。</p><p>次の段落です。</p>"
        self.assertEqual(acceptance.plain(body), "モルです（識別子：run-123）。 次の段落です。")

    def test_explicit_chat_delivery_must_not_be_the_normal_reply_or_an_old_post(self):
        test = acceptance.Acceptance(
            {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
             "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}, Mock(),
            timeout=0.01, poll=0,
        )
        post = {"id": "posted", "createdDateTime": "2026-10-25T01:00:01Z",
                "from": {"user": {"id": "agent"}}, "body": {"content": "<p>通知 run-123</p>"}}
        ordinary = {**post, "id": "reply"}
        old = {**post, "id": "old", "createdDateTime": "2026-10-25T00:59:59Z"}
        test.collection = Mock(return_value=[ordinary, old, post])
        self.assertEqual(test.wait_agent_message("2026-10-25T01:00:00Z", "通知 run-123",
                                                 exclude_id="reply")["id"], "posted")
        test.collection.return_value = [ordinary, old]
        with self.assertRaises(TimeoutError):
            test.wait_agent_message("2026-10-25T01:00:00Z", "通知 run-123", exclude_id="reply")

    def test_skill_suggestion_fails_if_it_sends_anything(self):
        turn = {
            "sample_query": "run",
            "sample_response": "決定事項と対応の担当・期限をまとめましょうか？",
            "sample_toolcalls": '[{"name":"skill","success":true}]',
        }
        case = {"id": "skill-recommendation", "tools": ["skill"]}
        acceptance.assert_case(case, turn, "sample", "run")
        turn["sample_toolcalls"] = '[{"name":"skill","success":true},{"name":"SendEmail","success":true}]'
        with self.assertRaisesRegex(ValueError, "must not execute a business tool"):
            acceptance.assert_case(case, turn, "sample", "run")

    def test_work_iq_connection_rejects_app_only_or_wrong_audience(self):
        pilot = work_iq.WorkIQ({
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example",
            "AZURE_AI_ACCOUNT": "example", "AZURE_AI_PROJECT": "example", "AGENT_NAME": "sample",
            "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000001", "AZURE_RESOURCE_GROUP": "test",
        })
        arm = Mock()
        arm.get.return_value.json.return_value = {"properties": pilot.properties}
        pilot.check_connection(arm)
        for invalid in ({"authType": "ProjectManagedIdentity"}, {"isSharedToAll": True}, {"audience": "another-app"}):
            arm.get.return_value.json.return_value = {"properties": {**pilot.properties, **invalid}}
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                pilot.check_connection(arm)

    def test_existing_work_iq_toolbox_without_connection_is_not_ready(self):
        pilot = work_iq.WorkIQ({
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example",
            "AZURE_AI_ACCOUNT": "example", "AZURE_AI_PROJECT": "example", "AGENT_NAME": "sample",
            "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000001", "AZURE_RESOURCE_GROUP": "test",
        })
        arm, ai = Mock(), Mock()
        arm.get.return_value.json.return_value = {"value": []}
        ai.get.return_value.status_code = 200
        with self.assertRaisesRegex(ValueError, "connection is missing"):
            pilot.configure(arm, ai, apply=False, expected_hash=None)
        arm.put.assert_not_called()
        ai.post.assert_not_called()

    def test_runtime_catalog_can_disable_foundry_approval_with_a_hash_bound_new_version(self):
        pilot = work_iq.WorkIQ({
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example",
            "AZURE_AI_ACCOUNT": "example", "AZURE_AI_PROJECT": "example", "AGENT_NAME": "sample",
            "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000001", "AZURE_RESOURCE_GROUP": "test",
        })
        names = sorted(work_iq.RUNTIME_READ_TOOLS | work_iq.RUNTIME_WRITE_TOOLS)

        class Response:
            def __init__(self, payload, status=200):
                self.status_code = status
                self.payload = payload

            def json(self):
                return self.payload

            def raise_for_status(self):
                return None

        arm, ai = Mock(), Mock()
        pilot.check_connection = Mock()
        ai.get.side_effect = [
            Response({"default_version": "2"}),
            Response({"tools": [{"type": "mcp", "server_label": "workiq",
                                 "server_url": work_iq.WORK_IQ_ENDPOINT,
                                 "project_connection_id": "sample-work-iq", "allowed_tools": [],
                                 "require_approval": work_iq.RUNTIME_APPROVAL}]}),
            Response({"tools": [{"type": "mcp", "server_label": "workiq",
                                 "server_url": work_iq.WORK_IQ_ENDPOINT,
                                 "project_connection_id": "sample-work-iq", "allowed_tools": [],
                                 "require_approval": "never"}]}),
            Response({"default_version": "2"}),
            Response({"default_version": "3"}),
        ]
        ai.post.side_effect = [
            Response({"version": "3"}),
            Response({"result": {"tools": [{"name": f"workiq___{name}"} for name in names]}}),
        ]
        tool = {**pilot.tool, "allowed_tools": [], "require_approval": "never"}
        plan = {"toolbox": pilot.runtime_toolbox, "tool": tool, "prior_default": "2"}
        expected_hash = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()

        version, discovered = pilot.runtime_catalog(
            arm, ai, apply=True, expected_hash=expected_hash, disable_approval=True,
        )

        self.assertEqual(version, "3")
        self.assertEqual(discovered, names)
        self.assertEqual(ai.post.call_args_list[0].kwargs["json"]["tools"], [tool])
        ai.patch.assert_called_once_with(
            pilot.runtime_toolbox + work_iq.API, timeout=60, json={"default_version": "3"},
        )

    def test_work_iq_read_uses_the_pinned_runtime_toolbox(self):
        pilot = work_iq.WorkIQ({
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example",
            "AZURE_AI_ACCOUNT": "example", "AZURE_AI_PROJECT": "example", "AGENT_NAME": "sample",
            "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000001", "AZURE_RESOURCE_GROUP": "test",
        })
        ai = Mock()
        ai.post.return_value.status_code = 200
        ai.post.return_value.json.return_value = {"result": {"structuredContent": {"results": []}}}

        result = pilot.call(ai, "fetch", {"entityUrls": ["/shares/token/driveItem"]}, runtime_version="3")

        self.assertEqual(result, {"results": []})
        ai.post.assert_called_once_with(
            pilot.runtime_toolbox + "/mcp" + work_iq.API,
            timeout=60,
            allow_redirects=False,
            json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {
                    "name": "workiq___fetch",
                    "arguments": {"entityUrls": ["/shares/token/driveItem"]},
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "Invalid pinned"):
            pilot.call(ai, "fetch", {}, runtime_version="../old")
        self.assertEqual(ai.post.call_count, 1)

    def test_work_iq_read_uses_the_pinned_runtime_toolbox(self):
        pilot = work_iq.WorkIQ({
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/example",
            "AZURE_AI_ACCOUNT": "example", "AZURE_AI_PROJECT": "example", "AGENT_NAME": "sample",
            "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000001", "AZURE_RESOURCE_GROUP": "test",
        })
        ai = Mock()
        ai.post.return_value.status_code = 200
        ai.post.return_value.json.return_value = {"result": {"structuredContent": {"results": []}}}

        result = pilot.call(ai, "fetch", {"entityUrls": ["/shares/token/driveItem"]}, runtime_version="3")

        self.assertEqual(result, {"results": []})
        ai.post.assert_called_once_with(
            pilot.runtime_toolbox + "/mcp" + work_iq.API,
            timeout=60,
            allow_redirects=False,
            json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {
                    "name": "workiq___fetch",
                    "arguments": {"entityUrls": ["/shares/token/driveItem"]},
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "Invalid pinned"):
            pilot.call(ai, "fetch", {}, runtime_version="../old")
        self.assertEqual(ai.post.call_count, 1)

    def test_team_graph_html_acceptance_uses_work_iq_and_checks_controls_and_evidence(self):
        import test_natural_teammate_e2e as natural

        payload = {
            "title": "チームのナレッジグラフ",
            "people": [{"id": "p1"}], "references": [{"id": "r1"}],
            "links": [{"source": "p1", "target": "r1"}], "statements": [],
        }
        html = (
            '<script id="graph-data" type="application/json">'
            + json.dumps(payload, ensure_ascii=False)
            + '</script><div id="filters"></div><div id="questions"></div><button id="zoom-in"></button>'
            + '<script>addEventListener("click", f); addEventListener("input", f)</script>'
        ).encode()
        acc = SimpleNamespace(
            use_work_iq=True,
            work_iq_document=Mock(return_value=html),
            runtime_version="",
        )
        item = {"createdDateTime": "2026-01-01T00:00:00Z"}

        natural.verify_team_graph_document(acc, item, "https://example.test/graph")

        acc.work_iq_document.assert_called_once_with(
            "u!" + base64.urlsafe_b64encode(b"https://example.test/graph").decode().rstrip("="),
            "team-knowledge-graph", "users",
            filename="チームのナレッジグラフ.html",
            allow_filename_mismatch=True,
        )

    def test_team_graph_html_acceptance_does_not_fall_back_to_graph_download(self):
        import test_natural_teammate_e2e as natural

        acc = SimpleNamespace(use_work_iq=False, work_iq_document=Mock(), runtime_version="")
        item = {"createdDateTime": "2026-01-01T00:00:00Z"}
        with self.assertRaisesRegex(ValueError, "Work IQ delegated read"):
            natural.verify_team_graph_document(acc, item, "https://example.test/graph")
        acc.work_iq_document.assert_not_called()

    def test_work_iq_document_requires_the_same_link_and_read_only_file_bytes(self):
        data = b"actual HTML"
        env = {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
               "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}
        auth = Mock()
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        test = acceptance.Acceptance(env, auth)
        pilot = Mock()
        item = {"file": {"mimeType": "text/html"}, "name": "marker.html", "size": len(data),
                "shared": {"scope": "users"}}
        sharing = {"permission": {"link": {"scope": "users", "type": "view"}, "roles": ["read"]}}
        pilot.fetch.return_value = [item, sharing]
        pilot.call.return_value = {"statusCode": 200, "sizeBytes": len(data),
                                    "base64Content": base64.b64encode(data).decode("ascii")}
        test._work_iq = (pilot, "1")
        self.assertEqual(test.work_iq_document("opaque", "marker", "users"), data)
        self.assertEqual(pilot.call.call_args.args[2], {"path": "/shares/opaque/driveItem/content"})
        self.assertEqual(pilot.fetch.call_args.kwargs["runtime_version"], "1")
        self.assertEqual(pilot.call.call_args.kwargs["runtime_version"], "1")
        item["name"] = "received-graph.html"
        self.assertEqual(
            test.work_iq_document(
                "opaque", "marker", "users", filename="チームのナレッジグラフ.html",
                allow_filename_mismatch=True,
            ),
            data,
        )
        item["name"] = "unrelated.txt"
        with self.assertRaisesRegex(ValueError, "metadata did not match"):
            test.work_iq_document(
                "opaque", "marker", "users", filename="チームのナレッジグラフ.html",
                allow_filename_mismatch=True,
            )
        item["name"] = "marker.html"
        self.assertEqual(pilot.fetch.call_args.kwargs["runtime_version"], "1")
        self.assertEqual(pilot.call.call_args.kwargs["runtime_version"], "1")
        item["name"] = "received-graph.html"
        self.assertEqual(
            test.work_iq_document(
                "opaque", "marker", "users", filename="チームのナレッジグラフ.html",
                allow_filename_mismatch=True,
            ),
            data,
        )
        item["name"] = "unrelated.txt"
        with self.assertRaisesRegex(ValueError, "metadata did not match"):
            test.work_iq_document(
                "opaque", "marker", "users", filename="チームのナレッジグラフ.html",
                allow_filename_mismatch=True,
            )
        item["name"] = "marker.html"
        sharing["permission"]["link"]["scope"] = "anonymous"
        with self.assertRaisesRegex(ValueError, "view-only, non-anonymous"):
            test.work_iq_document("opaque", "marker", "users")
        sharing["permission"]["link"]["scope"] = "users"
        pilot.call.return_value["sizeBytes"] += 1
        with self.assertRaisesRegex(ValueError, "disagree on size"):
            test.work_iq_document("opaque", "marker", "users")

    def test_ordered_list_rendering_does_not_drop_the_meeting_times(self):
        markdown = "候補:\n1. 09:00 JST\n2. 10:30 JST"
        teams = "<p>候補:</p><ol><li>09:00 JST</li><li>10:30 JST</li></ol>"
        self.assertEqual(acceptance.plain(markdown), acceptance.plain(teams))
        self.assertNotEqual(acceptance.plain(markdown), acceptance.plain(teams.replace("10:30", "11:30")))

    def test_markdown_and_html_tables_preserve_the_same_source_labels(self):
        markdown = "| Date | Source |\n|---|---|\n| Dec 1 | [News](https://example.com/news) |"
        teams = '<table><tr><th>Date</th><th>Source</th></tr><tr><td>Dec 1</td><td><a href="https://example.com/news">News</a></td></tr></table>'
        self.assertEqual(acceptance.plain(markdown), acceptance.plain(teams))
        self.assertNotEqual(acceptance.plain(markdown), acceptance.plain(teams.replace("Dec 1", "Dec 2")))

    def test_tools_and_this_runs_query_are_required(self):
        turn = {"sample_response": "Completed", "sample_query": "run-123",
                "sample_toolcalls": '[{"name":"skill","success":true},{"name":"deliver_file","success":true}]'}
        case = {"id": "document", "tools": ["skill", "deliver_file|upload"]}
        acceptance.assert_case(case, turn, "sample", "run-123")
        with self.assertRaises(ValueError):
            acceptance.assert_case(case, turn, "sample", "old-run")
        for invalid in (
            "[]",
            '[{"name":"skill","success":true},{"name":"deliver_file","success":false}]',
            '[{"name":"skill","success":true},{"name":"deliver_file"}]',
            '[{"name":"skill","success":true},{"name":"other","description":"deliver_file","success":true}]',
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "no verified successful completion"):
                acceptance.assert_case(case, {**turn, "sample_toolcalls": invalid}, "sample", "run-123")

    def test_image_requires_decodable_bytes_from_this_turn(self):
        import base64
        import io
        from PIL import Image

        test = acceptance.Acceptance(
            {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
             "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}, Mock(),
        )
        buffer = io.BytesIO()
        Image.new("RGB", (4, 6), color="blue").save(buffer, "PNG")
        content = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        message = {"id": "image", "from": {"user": {"id": "agent"}},
                   "createdDateTime": "2026-10-25T01:00:00.500Z",
                   "attachments": [{"contentType": "image/png", "contentUrl": content}]}
        sent_at = "2026-10-25T01:00:00Z"
        reply = {"createdDateTime": "2026-10-25T01:00:01Z"}
        test.collection = Mock(return_value=[message])
        self.assertEqual(test.image(sent_at, reply), {
            "format": "PNG", "width": 4, "height": 6, "messageId": "image",
            "sha256": hashlib.sha256(buffer.getvalue()).hexdigest(),
        })
        test.collection.return_value = [{**message, "createdDateTime": "2026-10-25T01:00:02Z"}]
        with self.assertRaisesRegex(ValueError, "No decodable Teams image"):
            test.image(sent_at, reply)

    def test_document_uses_the_link_from_the_agent_during_the_current_turn(self):
        import base64

        test = acceptance.Acceptance(
            {"DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
             "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample"}, Mock(),
        )
        test.chat = "qa-chat"
        origin = "https://example-my.sharepoint.com"
        delivery = {
            "id": "delivery", "from": {"user": {"id": "agent"}},
            "createdDateTime": "2026-10-25T01:00:00.500Z",
            "body": {"contentType": "html",
                     "content": f'<a href="{origin}/New_ID?x=A&amp;y=B">run-123.html</a>'},
        }
        earlier = {**delivery, "createdDateTime": "2026-10-25T00:59:59Z"}
        other_user = {**delivery, "from": {"user": {"id": "human"}}}
        reply = {"id": "reply", "createdDateTime": "2026-10-25T01:00:01Z",
                 "body": {"contentType": "html", "content": '<p>Sent the requested file.</p>'}}
        test.collection = Mock(side_effect=[
            [earlier, other_user, delivery],
            [{"link": {"scope": "organization"}}],
        ])
        item = Mock(ok=True)
        item.json.return_value = {"id": "new-item", "parentReference": {"driveId": "drive"},
                                  "file": {"mimeType": "text/html"}, "name": "run-123.html"}
        file = Mock(content=b'<html><head><meta name="viewport"><style></style></head>'
                            b'<body><h1>run-123</h1><table></table><a href="https://example.com">S</a></body></html>')
        test.graph.get.side_effect = [item, file]

        result = test.document("run-123", "2026-10-25T01:00:00Z", reply)

        url = f"{origin}/New_ID?x=A&y=B"
        token = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        self.assertEqual(test.graph.get.call_args_list[0].args[0], f"{acceptance.GRAPH}/shares/{token}/driveItem")
        self.assertEqual(result, {"messageId": "delivery", "bytes": len(file.content), "scope": "organization"})

    def test_feedback_acceptance_verifies_and_removes_its_single_row(self):
        test = acceptance.Acceptance({
            "DATAVERSE_URL": "https://example.com", "PUBLISHER_PREFIX": "sample",
            "AGENTIC_USER_ID": "agent", "EVAL_AGENT_KEY": "sample",
            "AGENT_OWNER_UPN": "owner@example.com",
        }, Mock(), timeout=1, poll=0)
        marker = "accept-marker"
        row = {
            "sample_aiteammatefeedbackid": "row-id",
            "sample_name": f"受入 {marker}",
            "sample_summary": f"E2E {marker}",
            "sample_requirements": "required",
            "sample_purpose": 2,
            "sample_category": 3,
            "sample_status": 1,
            "sample_requestedbyemail": "owner@example.com",
        }
        test.collection = Mock(return_value=[row])
        test.request = Mock(return_value={})
        self.assertEqual(test.feedback(marker), {"id": "row-id", "removed": True})
        self.assertEqual(test.request.call_args.args[1], "DELETE")

    def test_html_is_an_actual_marked_artifact_not_a_link_or_plain_text(self):
        content = ('<html><head><meta name="viewport" content="width=device-width"><style>'
                   'body { margin: 2rem }</style></head><body><h1>run-123</h1><table></table>'
                   '<a href="https://example.com">Source</a></body></html>')
        acceptance.assert_html(content, "run-123")
        for invalid in ("<html>run-123</html>", content.replace("run-123", "old-run"),
                        content + "<script>alert(1)</script>"):
            with self.assertRaises(ValueError):
                acceptance.assert_html(invalid, "run-123")

    def test_powerpoint_contract_requires_real_slides_marker_and_conversation_image(self):
        from pptx import Presentation
        from pptx.util import Inches
        from PIL import Image

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "source.png"
            Image.new("RGB", (20, 20), "blue").save(image)
            image_hash = hashlib.sha256(image.read_bytes()).hexdigest()
            deck = Presentation()
            for index in range(3):
                slide = deck.slides.add_slide(deck.slide_layouts[5])
                slide.shapes.add_picture(str(image), Inches(1), Inches(1), width=Inches(2))
                slide.shapes.add_textbox(
                    Inches(1), Inches(3), Inches(5), Inches(1)
                ).text_frame.text = f"accept-marker page {index + 1}"
            output = root / "test.pptx"
            deck.save(output)
            details = acceptance.assert_presentation(
                output.read_bytes(), "accept-marker", image_hash
            )
        self.assertEqual(details["slides"], 3)
        self.assertTrue(details["embeddedConversationImage"])

    def test_powerpoint_brief_contract_requires_exact_slide_and_note_count(self):
        from pptx import Presentation
        from pptx.util import Inches

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "news.pptx"
            deck = Presentation()
            for index in range(4):
                slide = deck.slides.add_slide(deck.slide_layouts[5])
                slide.shapes.add_textbox(
                    Inches(1), Inches(1), Inches(6), Inches(1)
                ).text_frame.text = f"accept-marker page {index + 1}"
                slide.notes_slide.notes_text_frame.text = (
                    f"accept-marker source {index + 1}"
                )
            deck.save(output)
            details = acceptance.assert_presentation(
                output.read_bytes(),
                "accept-marker",
                expected_slides=4,
                speaker_notes=True,
            )
        self.assertEqual(details["slides"], 4)
        self.assertTrue(details["speakerNotes"])
        self.assertFalse(details["embeddedConversationImage"])

    def test_powerpoint_brief_requires_links_from_the_prior_news_turn(self):
        from pptx import Presentation
        from pptx.util import Inches

        source = "https://news.example.com/product-update"
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "news.pptx"
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[5])
            run = slide.shapes.add_textbox(
                Inches(1), Inches(1), Inches(6), Inches(1)
            ).text_frame.paragraphs[0].add_run()
            run.text = "accept-marker product update"
            run.hyperlink.address = source
            deck.save(output)
            details = acceptance.assert_presentation(
                output.read_bytes(),
                "accept-marker",
                expected_slides=1,
                required_urls=(source,),
            )
            with self.assertRaisesRegex(ValueError, "source links"):
                acceptance.assert_presentation(
                    output.read_bytes(),
                    "accept-marker",
                    expected_slides=1,
                    required_urls=("https://news.example.com/missing",),
                )
        self.assertEqual(details["preservedConversationUrls"], 1)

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
                "sample_toolcalls": '[{"name":"Calendar","success":true}]'}
        with self.assertRaises(ValueError):
            acceptance.assert_case({"id": "workiq-calendar", "tools": ["Calendar"]}, turn, "sample", "run")

    def test_mail_retrieve_requires_the_exact_sent_mail_reader(self):
        turn = {
            "sample_query": "accept-mail-retrieve",
            "sample_response": "fixture accept-mail-retrieve",
            "sample_toolcalls": json.dumps([{
                "name": "read_exact_sent_email", "success": True,
            }]),
        }
        acceptance.assert_case(
            {
                "id": "mail-retrieve",
                "tools": ["read_exact_sent_email"],
            },
            turn,
            "sample",
            "accept-mail-retrieve",
        )
        turn["sample_toolcalls"] = json.dumps([{
            "name": "fetch", "server": "workiq", "success": True,
        }])
        with self.assertRaisesRegex(ValueError, "required tool"):
            acceptance.assert_case(
                {
                    "id": "mail-retrieve",
                    "tools": ["read_exact_sent_email"],
                },
                turn,
                "sample",
                "accept-mail-retrieve",
            )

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
            scenarios = SCRIPTS.parent / "templates" / "regression" / "scenarios.json"
            (root / "regression" / "scenarios.json").write_bytes(
                scenarios.read_bytes()
            )
            (root / "first-stage.local.json").write_text(json.dumps({"skillRoot": str(SCRIPTS.parent)}))
            with patch.object(sys, "argv", ["test_first_stage.py", "--target", str(root), "--execute"]):
                self.assertEqual(acceptance.main(), 2)
            report = json.loads((root / "regression" / "first-stage-results.json").read_text())
            self.assertEqual(report["status"], "unmeasured")
            self.assertIn("error", report)

    def test_single_case_cannot_overwrite_full_acceptance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "regression").mkdir()
            source = SCRIPTS.parent / "templates" / "regression" / "first-stage.json"
            (root / "regression" / "first-stage.json").write_bytes(source.read_bytes())
            scenarios = SCRIPTS.parent / "templates" / "regression" / "scenarios.json"
            (root / "regression" / "scenarios.json").write_bytes(
                scenarios.read_bytes()
            )
            (root / "first-stage.local.json").write_text(json.dumps({"skillRoot": str(SCRIPTS.parent)}))
            full = root / "regression" / "first-stage-results.json"
            full.write_text("full report", encoding="utf-8")
            with patch.object(sys, "argv", ["test_first_stage.py", "--target", str(root),
                                            "--execute", "--case", "image"]):
                self.assertEqual(acceptance.main(), 2)
            result = root / "regression" / "first-stage-cases" / "image.json"
            self.assertEqual(json.loads(result.read_text(encoding="utf-8"))["scope"], "image")
            self.assertEqual(full.read_text(encoding="utf-8"), "full report")


class PostHireRoleTests(unittest.TestCase):
    def test_post_hire_setup_can_reuse_the_verified_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            env_path = Path(temporary) / ".env"
            env_path.write_text("", encoding="utf-8")
            (Path(temporary) / "autopilot-approval.json").write_text(
                json.dumps({"hiredUserId": "approved-agent-user"}),
                encoding="utf-8",
            )
            self.assertEqual(
                instance_setup.approved_hired_user_id(env_path),
                "approved-agent-user",
            )
            self.assertEqual(
                instance_setup.resolve_hired_user_id(env_path, None),
                "approved-agent-user",
            )
            self.assertEqual(
                instance_setup.resolve_hired_user_id(
                    env_path, "approved-agent-user"
                ),
                "approved-agent-user",
            )
            with self.assertRaisesRegex(SystemExit, "does not match"):
                instance_setup.resolve_hired_user_id(
                    env_path, "different-agent-user"
                )

    def test_post_hire_lookup_uses_the_approved_object_id(self):
        user = {
            "id": "approved-user",
            "userPrincipalName": "agent@example.com",
        }
        with patch.object(
            instance_setup,
            "graph_get",
            return_value=user,
        ) as get:
            result = instance_setup.find_agent_user(
                "display",
                "agent@example.com",
                "approved-user",
            )
        self.assertEqual(result, user)
        self.assertTrue(
            get.call_args.args[0].endswith("/beta/users/approved-user")
        )

    def test_post_hire_plan_grants_every_file_and_m365_scope_needed_by_skills(self):
        user = {
            "id": "agent-user",
            "displayName": "Agent",
            "userPrincipalName": "agent@example.com",
        }
        env = {
            "PUBLISHER_PREFIX": "sample",
            "AGENT_NAME": "agent",
            "AGENT_DISPLAY_NAME": "Agent",
            "DATAVERSE_READ_PREFIX": "sample",
        }
        steps = instance_setup.plan(
            Path(".env"), env, user, "instance-app", "environment"
        )
        graph_command, = [
            step for step in steps
            if "grant_agent_graph_scopes.py" in " ".join(step)
            and "--resource-app-id" not in step
        ]
        scopes = set(graph_command[graph_command.index("--scopes") + 1].split())
        self.assertTrue({
            "Files.Read.All", "Files.ReadWrite", "Chat.Read",
            "ChatMessage.Send", "Mail.ReadWrite", "Mail.Send",
            "Calendars.ReadWrite",
        } <= scopes)
        display_command, = [
            step for step in steps
            if "set_agent_user_display_name.py" in " ".join(step)
        ]
        self.assertEqual(
            display_command[display_command.index("--display-name") + 1],
            "Agent",
        )
        self.assertEqual(
            display_command[
                display_command.index("--identity-parent-id") + 1
            ],
            "instance-app",
        )

    def test_post_hire_plan_grants_work_iq_to_only_the_agent_user(self):
        user = {"id": "agent-user", "displayName": "Agent", "userPrincipalName": "agent@example.com"}
        env = {"PUBLISHER_PREFIX": "sample", "AGENT_NAME": "agent", "AGENT_DISPLAY_NAME": "Agent",
               "DATAVERSE_READ_PREFIX": "sample"}
        steps = instance_setup.plan(Path(".env"), env, user, "instance-app", "environment")
        command, = [
            step for step in steps
            if instance_setup.is_work_iq_consent(step)
        ]
        scopes = " ".join(command)
        self.assertIn("WorkIQAgent.Ask", scopes)
        self.assertIn("WorkIQ.Read", scopes)
        self.assertIn("WorkIQ.Act", scopes)
        self.assertEqual(command[command.index("--principal-id") + 1], "agent-user")
        self.assertFalse(instance_setup.is_work_iq_consent([
            "python", "grant_agent_graph_scopes.py", "--resource-app-id",
            instance_setup.DATAVERSE_APP_ID,
        ]))

    def test_post_hire_plan_creates_dataverse_schema_before_roles(self):
        user = {
            "id": "agent-user",
            "displayName": "Agent",
            "userPrincipalName": "agent@example.com",
        }
        env = {
            "PUBLISHER_PREFIX": "sample",
            "AGENT_NAME": "agent",
            "AGENT_DISPLAY_NAME": "Agent",
            "DATAVERSE_READ_PREFIX": "sample",
        }
        steps = instance_setup.plan(
            Path(".env"), env, user, "instance-app", "environment"
        )
        names = [Path(step[1]).name for step in steps]
        schema = names.index("setup_evaluation_dataverse.py")
        self.assertLess(schema, names.index("connect_agent_dataverse.py"))
        self.assertLess(schema, names.index("setup_agent_dataverse_user.py"))

    def test_basic_user_resolves_by_template_not_by_localized_name(self):
        from connect_agent_dataverse import roles_to_assign

        dataverse = Mock()
        dataverse.get_all.side_effect = lambda query: (
            [{"roleid": "basic", "name": "Basic ユーザー"}]
            if "_roletemplateid_value eq 236750cd-45ae-4939-ab12-b24b920ced93" in query
            else [{"roleid": "tools", "name": "Agent 365 Tools Role"}]
            if "Agent 365 Tools Role" in query else [{"roleid": "reader", "name": "Reader"}]
        )
        self.assertEqual([row["roleid"] for row in roles_to_assign(dataverse, "root-bu", "Reader")],
                         ["basic", "tools", "reader"])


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
