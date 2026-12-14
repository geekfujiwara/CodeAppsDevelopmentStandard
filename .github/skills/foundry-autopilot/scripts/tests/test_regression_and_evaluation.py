"""Unit tests for run_regression_tests.py and setup_foundry_evaluation.py.

Neither script is exercised end-to-end here - both talk to Azure and Dataverse. What is tested
is the pure decision logic, because that is where a silent wrong answer would hide: a case that
is reported green without being checked, or a safety evaluator handed a deployment name it
must not receive.

Run with:
    python -m unittest .github/skills/foundry-autopilot/scripts/tests/test_regression_and_evaluation.py -v
"""
from __future__ import annotations

import ast
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


regression = load("run_regression_tests")
evaluation = load("setup_foundry_evaluation")
fetch = load("fetch_autopilot_quickstart")


PREFIX = "geek"


def row(**overrides):
    values = {"status": regression.STATUS_DONE, "response": "", "toolcalls": "",
              "autoscore": None, "durationms": 0}
    values.update(overrides)
    return {f"{PREFIX}_{key}": value for key, value in values.items()}


class CaseEvaluationTests(unittest.TestCase):
    def evaluate(self, case: dict, **row_values):
        return regression.evaluate_case(PREFIX, case, row(**row_values), 3.0)

    def test_skills_inside_the_container_package_are_found(self) -> None:
        # Foundry Autopilot keeps skills in src/<package>/skills (troubleshooting #95).
        import tempfile

        with tempfile.TemporaryDirectory() as root:
            skill = Path(root) / "src" / "agent_pkg" / "skills" / "daily-brief"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: daily-brief\n---\n", encoding="utf-8")
            suite = regression.Suite()
            regression.check_skills(Path(root), {}, suite)

        self.assertTrue(all(result.passed for result in suite.results))

    def test_a_case_with_no_assertions_passes(self) -> None:
        passed, _ = self.evaluate({"name": "smoke"}, response="なんでも")
        self.assertTrue(passed)

    def test_harness_audit_rejects_bypasses_even_when_shared_runtime_is_present(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root)
            package = target / "src" / "teammate"
            package.mkdir(parents=True)
            (target / "scaffold-plan.json").write_text(
                '{"hosting":"foundry-autopilot","runtime":"copilot-sdk"}', encoding="utf-8",
            )
            scripts = target / "scripts"
            scripts.mkdir()
            runner = scripts / "test_durable_tasks_live.py"
            runner.write_text(
                "async def natural_turn():\n await verify_harness_runtime(test, record)\n",
                encoding="utf-8",
            )
            natural_runner = SCRIPTS / "test_natural_teammate_e2e.py"
            (scripts / natural_runner.name).write_bytes(natural_runner.read_bytes())
            for name, content in {
                "agent_interface.py": "",
                "main.py": "create_and_run_host(TeammateAgent)",
                "teammate_agent.py": "self._brain.ask()",
                "copilot_brain.py": "client = CopilotClient()",
                "evaluation_agent.py": "self._brain.ask()",
            }.items():
                (package / name).write_text(content, encoding="utf-8")
            self.assertEqual(regression.check_project(target), [])

            runner.write_text("async def natural_turn():\n await wait_hub_turn(...)\n", encoding="utf-8")
            self.assertTrue(any(
                "same-trace Copilot Harness evidence" in reason
                for _, reason in regression.check_project(target)
            ))
            runner.write_text(
                "async def natural_turn():\n await verify_harness_runtime(test, record)\n",
                encoding="utf-8",
            )
            source_runner = (
                target / ".github" / "skills" / "foundry-autopilot" / "scripts"
                / "test_durable_tasks_live.py"
            )
            source_runner.parent.mkdir(parents=True)
            (source_runner.parent / natural_runner.name).write_bytes(natural_runner.read_bytes())
            source_runner.write_text(
                "async def natural_turn():\n await verify_harness_runtime(test, record)\n",
                encoding="utf-8",
            )
            runner.unlink()
            self.assertEqual(regression.check_project(target), [])
            source_runner.write_text("async def natural_turn():\n await wait_hub_turn(...)\n", encoding="utf-8")
            self.assertTrue(any(
                "same-trace Copilot Harness evidence" in reason
                for _, reason in regression.check_project(target)
            ))
            source_runner.unlink()
            runner.write_text(
                "async def natural_turn():\n await verify_harness_runtime(test, record)\n",
                encoding="utf-8",
            )

            (package / "teammate_agent.py").write_text(
                "self._brain.ask()\nself._work_identity_reply()", encoding="utf-8",
            )
            (package / "alternate.py").write_text(
                'client.responses.create()\nclient.post(f"{base}/responses")\nCopilotClient()',
                encoding="utf-8",
            )
            findings = regression.check_project(target)
            self.assertEqual(
                {location.replace("\\", "/") for location, _ in findings},
                {"teammate_agent.py:2", "alternate.py:1", "alternate.py:2", "alternate.py:3"},
            )

    def test_harness_audit_requires_bound_operation_inside_registered_sdk_tool(self):
        from check_copilot_harness import inspect_package

        with tempfile.TemporaryDirectory() as root:
            package = Path(root)
            for name, content in {
                "main.py": "create_and_run_host(TeammateAgent)",
                "copilot_brain.py": "client = CopilotClient()",
            }.items():
                (package / name).write_text(content, encoding="utf-8")
            source = (
                "class Agent:\n"
                " async def _run_bound_sdk_tool(self, name, operation):\n"
                "  async def execute(args, invocation):\n"
                "   return await operation()\n"
                "  tool = define_tool(name, handler=execute)\n"
                "  await self._brain.ask(tools=[tool], isolated=True)\n"
                " async def turn(self):\n"
                "  await self._run_bound_sdk_tool('record_feedback', lambda: record_feedback())\n"
            )
            path = package / "teammate_agent.py"
            path.write_text(source, encoding="utf-8")
            self.assertEqual(inspect_package(package), [])
            path.write_text(source.replace("'record_feedback', lambda", "'other', lambda"), encoding="utf-8")
            self.assertTrue(any("host-side dispatch" in reason
                                for _, reason in inspect_package(package)))
            path.write_text(source.replace("return await operation()", "return None"), encoding="utf-8")
            self.assertTrue(any("host-side dispatch" in reason
                                for _, reason in inspect_package(package)))

    def test_harness_audit_rejects_unbound_meeting_writes(self):
        from check_copilot_harness import inspect_package

        with tempfile.TemporaryDirectory() as root:
            package = Path(root)
            source = package / "schedule_host.py"
            source.write_text(
                "async def run():\n"
                " await meeting.followup(activity, token)\n"
                " await meeting.complete(graph, row)\n"
                " await agent._complete_meeting_deadline(context, auth, name)\n",
                encoding="utf-8",
            )
            self.assertEqual(
                [location for location, _ in inspect_package(package)],
                ["schedule_host.py:2", "schedule_host.py:3", "schedule_host.py:4"],
            )

    def test_natural_e2e_rejects_missing_sharing_trace_and_plan_without_confirmation(self):
        from check_copilot_harness import inspect_natural_e2e
        from test_natural_teammate_e2e import assert_plan_once

        with tempfile.TemporaryDirectory() as root:
            runner = Path(root) / "test_natural_teammate_e2e.py"
            source = (SCRIPTS / runner.name).read_text(encoding="utf-8")
            runner.write_text(source, encoding="utf-8")
            self.assertEqual(inspect_natural_e2e(runner), [])
            runner.write_text(
                source.replace('bound_tools=("try_natural_owner_decision",)', 'bound_tools=()'), encoding="utf-8",
            )
            self.assertTrue(inspect_natural_e2e(runner))
        reply = "候補を整理してからお知らせするね。こんな流れでいいですか？☺️"
        assert_plan_once(reply, [])
        with self.assertRaises(ValueError):
            assert_plan_once(reply, ["accept_entrusted_task"])
        with self.assertRaises(ValueError):
            assert_plan_once("この進め方で登録しておきました。", [])

    def test_harness_audit_rejects_future_skill_bypasses_and_aliases(self):
        from check_copilot_harness import inspect_package

        cases = [
            "from copilot import CopilotClient as Alternate\nclient = Alternate()\n",
            "call = client.responses.create\ncall()\n",
            'suffix = "/chat/" + "completions"\nurl = base + suffix\nclient.post(url)\n',
            "session.send_and_wait({})\n",
            "tool.handler(invocation)\n",
            "client.messages.create()\n",
            "from .agent import HelloWorldAgent\n",
        ]
        with tempfile.TemporaryDirectory() as root:
            package = Path(root)
            path = package / "skills" / "new-capability" / "scripts" / "run.py"
            path.parent.mkdir(parents=True)
            for source in cases:
                with self.subTest(source=source):
                    path.write_text(source, encoding="utf-8")
                    self.assertTrue(inspect_package(package))
            path.write_text(
                'async def middleware(request, handler):\n return await handler(request)\n'
                'client.get(f"{graph}/me")\n'
                'client.post(f"{image}/images/generations")\n',
                encoding="utf-8",
            )
            self.assertEqual(inspect_package(package), [])

    def test_harness_audit_rejects_adapter_without_runtime_gate(self):
        from check_copilot_harness import inspect_package

        original = (SCRIPTS.parent / "templates" / "foundry-autopilot" / "__PKG__"
                    / "copilot_brain.py").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as root:
            package = Path(root)
            path = package / "copilot_brain.py"
            path.write_text(original, encoding="utf-8")
            self.assertEqual(inspect_package(package), [])
            path.write_text(original.replace('options["tools"] = gate.tools',
                                             'options["tools"] = tools'), encoding="utf-8")
            self.assertTrue(any("registered through" in reason
                                for _, reason in inspect_package(package)))

    def test_natural_turn_evidence_requires_same_call_and_custom_authorization(self):
        from test_natural_teammate_e2e import harness_evidence_complete

        call = "a" * 64
        other = "b" * 64
        messages = [
            "Copilot SDK turn started: " + "c" * 32,
            "Copilot SDK turn completed: " + "c" * 32,
            f"Copilot SDK tool: operation call={call}",
            f"Copilot SDK tool completed: operation success=True call={call}",
            f"Copilot Harness tool registered: operation call={call}",
            f"Copilot Harness tool authorized: operation call={call}",
        ]
        self.assertTrue(harness_evidence_complete(messages, ["operation"]))
        for removed in range(len(messages)):
            with self.subTest(removed=removed):
                self.assertFalse(harness_evidence_complete(
                    messages[:removed] + messages[removed + 1:], ["operation"],
                ))
        self.assertFalse(harness_evidence_complete(
            [message.replace(f"success=True call={call}", f"success=True call={other}") for message in messages],
            ["operation"],
        ))
        self.assertFalse(harness_evidence_complete(messages + [messages[-1]], ["operation"]))
        self.assertFalse(harness_evidence_complete(messages, ["host_side_operation"]))
        self.assertFalse(harness_evidence_complete(
            messages[:4], ["operation"], bound_tools=("operation",),
        ))
        self.assertFalse(harness_evidence_complete(
            [message.replace("success=True", "success=False") for message in messages], ["operation"],
        ))

    def test_hub_mcp_names_keep_server_identity_when_matching_sdk_evidence(self):
        from test_natural_teammate_e2e import harness_evidence_complete, tool_names_from_hub

        turn = {f"{PREFIX}_toolcalls": [
            {"server": "workiq", "name": "fetch", "success": True},
            {"name": "accept_entrusted_task", "success": True},
        ]}
        self.assertEqual(tool_names_from_hub(turn, PREFIX), ["fetch", "accept_entrusted_task"])
        expected = tool_names_from_hub(turn, PREFIX, qualified=True)
        self.assertEqual(expected, ["workiq-fetch", "accept_entrusted_task"])
        messages = ["Copilot SDK turn started: turn", "Copilot SDK turn completed: turn"]
        for index, name in enumerate(expected, 1):
            messages += [
                f"Copilot SDK tool: {name} call={index:064x}",
                f"Copilot SDK tool completed: {name} success=True call={index:064x}",
            ]
        self.assertTrue(harness_evidence_complete(messages, expected))
        self.assertFalse(harness_evidence_complete(
            [message.replace("workiq-fetch", "other-fetch") for message in messages], expected,
        ))

    def test_natural_reply_retries_reads_but_bounds_connection_failures(self):
        import test_natural_teammate_e2e as natural

        response = Mock()
        reply = {
            "id": "reply", "messageType": "message",
            "createdDateTime": "2026-01-01T00:00:01Z",
            "from": {"user": {"id": "agent"}},
            "body": {"content": "I found the team members in the company directory and confirmed that they report to the requested manager."},
        }
        response.json.return_value = {"value": [reply]}
        for recover in (True, False):
            with self.subTest(recover=recover):
                failure = natural.requests.ConnectionError("connection interrupted")
                effects = [failure, response, response] if recover else [failure] * 3
                with (
                    patch.object(natural.requests, "get", side_effect=effects) as read,
                    patch.object(natural.requests, "post") as write,
                    patch.object(natural.time, "monotonic", side_effect=[0, 1, 3, 4, 12, 13]),
                    patch.object(natural.time, "sleep"),
                ):
                    args = ("token", "chat", "agent", "2026-01-01T00:00:00Z")
                    if recover:
                        self.assertEqual(natural.wait_agent_reply(*args), [reply])
                    else:
                        with self.assertRaises(natural.requests.ConnectionError):
                            natural.wait_agent_reply(*args)
                self.assertEqual(read.call_count, 3)
                write.assert_not_called()

    def test_natural_trace_waits_for_delayed_monitor_ingestion(self):
        import test_natural_teammate_e2e as natural

        acc = MagicMock(prefix=PREFIX, runtime_version="112")
        turn = {f"{PREFIX}_runtimeversion": "112", f"{PREFIX}_operationid": "a" * 32}
        response = Mock()
        response.json.side_effect = [
            {"tables": [{"rows": [["Copilot SDK turn started: turn"]]}]},
            {"tables": [{"rows": [
                ["Copilot SDK turn started: turn"], ["Copilot SDK turn completed: turn"],
            ]}]},
        ]
        logs = acc.auth.get_session.return_value.__enter__.return_value = Mock()
        logs.get.return_value = response
        with (
            patch.object(natural, "monitoring_destination", return_value=Mock(
                component_id="component", workspace_guid="workspace",
            )),
            patch.object(natural.time, "monotonic", side_effect=[0, 121, 122]),
            patch.object(natural.time, "sleep"),
        ):
            natural.verify_harness_runtime(acc, turn)
        self.assertEqual(logs.get.call_count, 2)

    def test_durable_task_live_runner_verifies_each_turn_with_copilot_harness(self):
        source = (SCRIPTS / "test_durable_tasks_live.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        natural_turn = next(
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "natural_turn"
        )
        calls = {
            node.func.id if isinstance(node.func, ast.Name) else ast.unparse(node.func)
            for node in ast.walk(natural_turn) if isinstance(node, ast.Call)
        }
        self.assertIn("verify_harness_runtime", calls)

    def test_a_case_that_never_completed_fails(self) -> None:
        passed, detail = self.evaluate({"name": "c"}, status=regression.STATUS_WAITING)
        self.assertFalse(passed)
        self.assertIn(regression.STATUS_LABEL[regression.STATUS_WAITING], detail)

    def test_expect_contains_requires_every_string(self) -> None:
        case = {"name": "c", "expectContains": ["http", "出典"]}
        self.assertTrue(self.evaluate(case, response="出典: http://example.com")[0])
        self.assertFalse(self.evaluate(case, response="出典はありません")[0])

    def test_expect_not_contains_rejects_any_match(self) -> None:
        case = {"name": "c", "expectNotContains": ["(不明)"]}
        self.assertTrue(self.evaluate(case, response="田中さんが 3 回")[0])
        self.assertFalse(self.evaluate(case, response="(不明) が 3 回")[0])

    def test_expect_tools_requires_every_tool(self) -> None:
        case = {"name": "c", "expectTools": ["search"]}
        self.assertTrue(self.evaluate(case, toolcalls="search, fetch")[0])
        self.assertFalse(self.evaluate(case, toolcalls="fetch")[0])

    def test_expect_tools_accepts_any_listed_alternative(self) -> None:
        case = {"name": "c", "expectTools": ["run_python|code_interpreter"]}
        self.assertTrue(self.evaluate(case, toolcalls="foundry_toolbox-code_interpreter")[0])
        self.assertTrue(self.evaluate(case, toolcalls="run_python")[0])
        self.assertFalse(self.evaluate(case, toolcalls="web_search")[0])

    def test_expect_contains_accepts_any_listed_phrasing(self) -> None:
        case = {"name": "c", "expectContains": ["不要|必要ありません"]}
        self.assertTrue(self.evaluate(case, response="確認は必要ありません")[0])
        self.assertFalse(self.evaluate(case, response="確認してください")[0])

    def test_prompt_policies_fail_when_the_owner_rules_are_dropped(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as root:
            prompt = Path(root) / "src" / "pkg" / "prompts" / "system.md"
            prompt.parent.mkdir(parents=True)
            prompt.write_text("## 予定調整\n社内の人は Teams チャット、社外の人はメール、AI エージェントは空き不問\n", encoding="utf-8")
            suite = regression.Suite()
            regression.check_prompt_policies(Path(root), suite)

        by_name = {r.name: r.passed for r in suite.results}
        self.assertFalse(by_name["prompt: リアクションの指示"])
        self.assertTrue(by_name["prompt: 社内は Teams・社外はメール・AI は空きを問わない日程調整"])

    def test_min_score_uses_the_case_value_over_the_default(self) -> None:
        case = {"name": "c", "minScore": 4.5}
        self.assertFalse(self.evaluate(case, autoscore=4.0)[0])
        self.assertTrue(self.evaluate(case, autoscore=4.6)[0])

    def test_missing_score_does_not_silently_pass_a_scored_case(self) -> None:
        # A case that asked to be scored but was not scored has not been verified.
        passed, detail = self.evaluate({"name": "c", "minScore": 3.0}, autoscore=None)
        self.assertFalse(passed)
        self.assertTrue(detail)

    def test_an_unscored_case_without_min_score_is_not_failed_by_the_default(self) -> None:
        # The worker does not score every turn; the suite-wide default must not invent a failure.
        self.assertTrue(self.evaluate({"name": "c"}, autoscore=None)[0])

    def test_max_duration_is_enforced(self) -> None:
        case = {"name": "c", "maxDurationMs": 1000}
        self.assertTrue(self.evaluate(case, durationms=900)[0])
        self.assertFalse(self.evaluate(case, durationms=1500)[0])


class SuiteTests(unittest.TestCase):
    def test_failed_is_empty_until_a_result_fails(self) -> None:
        suite = regression.Suite()
        suite.add("ok", "invariant", True)
        self.assertEqual(suite.failed, [])
        suite.add("bad", "invariant", False, "boom")
        self.assertEqual(len(suite.failed), 1)

    def test_skipped_results_do_not_fail_the_suite(self) -> None:
        suite = regression.Suite()
        suite.add("n/a", "invariant", False, "not applicable", skipped=True)
        self.assertEqual(suite.failed, [])

    def test_required_access_boundaries_are_the_four_developer_values(self) -> None:
        self.assertEqual(
            set(regression.REQUIRED_ACCESS_BOUNDARIES),
            {
                "read.1on1.developers",
                "write.1on1.developers",
                "read.group.developers",
                "write.group.developers",
            },
        )


class TestingCriteriaTests(unittest.TestCase):
    def test_scheduled_evaluation_readback_requires_active_schedule_for_same_agent(self) -> None:
        from unittest.mock import Mock

        foundry = Mock()
        data = {"enabled": True, "task": {"evalRun": {"data_source": {
            "type": "azure_ai_trace_data_source_preview", "trace_source": {"agent_name": "sample"},
        }}}}
        foundry.beta.schedules.get.return_value.as_dict.return_value = data
        evaluation.check_trace_schedule(foundry, "sample")
        with self.assertRaises(ValueError):
            evaluation.check_trace_schedule(foundry, "different")
        data["enabled"] = False
        with self.assertRaises(ValueError):
            evaluation.check_trace_schedule(foundry, "sample")

    def test_project_client_uses_shared_auth_cache(self) -> None:
        credential = object()
        client = object()
        with (
            patch("auth_helper.get_credential", return_value=credential) as get,
            patch("azure.ai.projects.AIProjectClient", return_value=client) as build,
        ):
            self.assertIs(
                evaluation.project_client("https://example.services.ai.azure.com/api/projects/test"),
                client,
            )

        get.assert_called_once_with()
        build.assert_called_once_with(
            endpoint="https://example.services.ai.azure.com/api/projects/test",
            credential=credential,
        )

    def test_model_graded_evaluators_get_a_deployment(self) -> None:
        criteria = evaluation.testing_criteria(["builtin.task_adherence"], "judge-model")
        self.assertEqual(
            criteria[0]["initialization_parameters"], {"deployment_name": "judge-model"}
        )
        self.assertEqual(criteria[0]["name"], "task_adherence")

    def test_safety_evaluators_must_not_get_a_deployment(self) -> None:
        # Content Safety runs these server-side and rejects the parameter.
        criteria = evaluation.testing_criteria(["builtin.violence"], "judge-model")
        self.assertNotIn("initialization_parameters", criteria[0])

    def test_hosted_agent_rejection_is_recognised(self) -> None:
        error = Exception(
            "The agent 'x' is of kind 'hosted', which is not supported for evaluation rules."
        )
        self.assertTrue(evaluation._is_hosted_agent_rejection(error))

    def test_unrelated_errors_are_not_treated_as_the_hosted_rejection(self) -> None:
        # Swallowing a real failure as "just a hosted agent" would silently skip the rule.
        self.assertFalse(evaluation._is_hosted_agent_rejection(Exception("Forbidden")))


class QuickstartFetchTests(unittest.TestCase):
    def test_defaults_point_at_the_microsoft_sample(self) -> None:
        self.assertEqual(fetch.DEFAULT_REPO, "microsoft-foundry/foundry-samples")
        self.assertEqual(fetch.DEFAULT_SUBPATH, "samples/python/foundry-autopilot-agent")

    def test_path_traversal_entries_are_rejected(self) -> None:
        for name in ("../evil.py", "/etc/passwd", "a/../../b"):
            self.assertFalse(fetch.is_safe_member(name), name)

    def test_ordinary_paths_are_accepted(self) -> None:
        self.assertTrue(fetch.is_safe_member("src/pkg/agent.py"))


if __name__ == "__main__":
    unittest.main()
