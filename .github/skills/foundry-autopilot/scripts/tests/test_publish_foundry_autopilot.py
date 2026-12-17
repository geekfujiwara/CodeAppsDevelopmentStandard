"""Unit tests for publish_foundry_autopilot.py without Azure or Graph calls."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "publish_foundry_autopilot.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))

_spec = importlib.util.spec_from_file_location("publish_foundry_autopilot", SCRIPT_PATH)
publish = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = publish
assert _spec.loader is not None
_spec.loader.exec_module(publish)

BASE_ENV = {
    "AZURE_OPENAI_DEPLOYMENT": "gpt-chat-latest",
    "ACR_LOGIN_SERVER": "example.azurecr.io",
    "AGENT_IMAGE_NAME": "teammate",
    "AGENT_DISPLAY_NAME": "Teammate",
    "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000000",
    "AZURE_RESOURCE_GROUP": "rg-test",
    "AZURE_AI_ACCOUNT": "acct-test",
    "AZURE_AI_PROJECT": "proj-test",
}


class VersionBodyTests(unittest.TestCase):
    """The container only registers generate_image when it sees IMAGE_MODEL_DEPLOYMENT."""

    def env_vars(self, extra: dict[str, str]) -> dict:
        with patch.dict(publish.os.environ, {**BASE_ENV, **extra}, clear=True):
            body = publish.build_version_body()
        return body["definition"]["environment_variables"]

    def test_image_deployment_is_passed_to_the_container(self) -> None:
        env_vars = self.env_vars({"IMAGE_MODEL_DEPLOYMENT": "gpt-image-2"})

        self.assertEqual(env_vars["IMAGE_MODEL_DEPLOYMENT"], "gpt-image-2")

    def test_verified_build_digest_can_pin_the_version(self):
        digest = "sha256:" + "a" * 64
        with patch.dict(publish.os.environ, {**BASE_ENV, "AGENT_IMAGE_TAG": "unique",
                                             "AGENT_IMAGE_DIGEST": digest}, clear=True):
            self.assertEqual(publish.build_version_body()["definition"]["image"],
                             f"example.azurecr.io/teammate@{digest}")
            publish.os.environ["AGENT_IMAGE_DIGEST"] = "sha256:incomplete"
            with self.assertRaises(publish.PreflightError):
                publish.build_version_body()

    def test_owner_uses_non_reserved_hosted_agent_environment_name(self) -> None:
        env_vars = self.env_vars({
            "AGENT_OWNER_ID": "sample-owner",
            "AGENT_OWNER_UPN": "Owner@Example.com",
            "AGENT_UPN": "Teammate@Example.com",
        })
        self.assertEqual(env_vars["TEAMMATE_OWNER_ID"], "sample-owner")
        self.assertEqual(env_vars["TEAMMATE_OWNER_UPN"], "owner@example.com")
        self.assertEqual(env_vars["TEAMMATE_AGENT_UPN"], "teammate@example.com")
        self.assertFalse(any(key.startswith(("AGENT_", "FOUNDRY_")) for key in env_vars))

    def test_version_body_rejects_reserved_platform_variables(self) -> None:
        with patch.dict(publish.os.environ, BASE_ENV, clear=True):
            body = publish.build_version_body()
        body["definition"]["environment_variables"]["AGENT_MAILBOX_ID"] = (
            "not-a-client-id"
        )

        with self.assertRaisesRegex(
            SystemExit,
            "プラットフォーム予約変数",
        ):
            publish.assert_autopilot_version_body(body)

    def test_image_deployment_is_omitted_when_unset(self) -> None:
        env_vars = self.env_vars({})

        self.assertNotIn("IMAGE_MODEL_DEPLOYMENT", env_vars)

    def test_blank_image_deployment_is_omitted(self) -> None:
        env_vars = self.env_vars({"IMAGE_MODEL_DEPLOYMENT": "   "})

        self.assertNotIn("IMAGE_MODEL_DEPLOYMENT", env_vars)

    def test_anthropic_provider_and_evaluation_judge_are_forwarded(self) -> None:
        env_vars = self.env_vars({
            "COPILOT_MODEL_PROVIDER": "anthropic",
            "COPILOT_MODEL_ENDPOINT": "https://acct.services.ai.azure.com/anthropic",
            "EVALUATION_JUDGE_DEPLOYMENT": "gpt-judge",
        })

        self.assertEqual(env_vars["COPILOT_MODEL_PROVIDER"], "anthropic")
        self.assertEqual(
            env_vars["COPILOT_MODEL_ENDPOINT"],
            "https://acct.services.ai.azure.com/anthropic",
        )
        self.assertEqual(env_vars["EVAL_JUDGE_DEPLOYMENT"], "gpt-judge")


    def test_meeting_routine_exposes_invocations_without_enabling_the_periodic_timer(self) -> None:
        config = {**BASE_ENV, "MEETING_COORDINATION_ENABLED": "true", "SCHEDULE_ENABLED": "false"}
        with patch.dict(publish.os.environ, config, clear=True):
            body = publish.build_version_body()
        self.assertIn({"protocol": "invocations", "version": "v1"}, body["definition"]["container_protocol_versions"])
        self.assertIn("invocations", body["agent_endpoint"]["protocol_configuration"])
        self.assertEqual(body["definition"]["environment_variables"]["SCHEDULE_ENABLED"], "false")


class MeetingRoutinePreflightTests(unittest.TestCase):
    def test_manual_only_keeps_agent_gate_but_does_not_require_routine_evidence(self) -> None:
        config = {**BASE_ENV, "MEETING_COORDINATION_ENABLED": "true", "MEETING_COORDINATION_MANUAL_ONLY": "true",
                  "AGENTIC_USER_ID": "hired-user", "ORGANIZATION_INTERNAL_DOMAINS": "example.com",
                  "AGENT_NAME": "teammate",
                  "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/test"}
        current = {"status": "active", "digital_worker_type": "m365",
                   "blueprint": {"client_id": "blueprint"}, "instance_identity": {"principal_id": "principal"}}
        with patch.dict(publish.os.environ, config, clear=True), \
                patch.object(publish, "latest_version_number", return_value=1), \
                patch.object(publish, "foundry_request", return_value=current), \
                patch.object(publish, "check_meeting_routine_evidence") as routine:
            publish.check_meeting_deadline()
            routine.assert_not_called()
            with patch.dict(publish.os.environ, {"MEETING_COORDINATION_MANUAL_ONLY": "invalid"}):
                with self.assertRaisesRegex(publish.PreflightError, "true / false"):
                    publish.check_meeting_deadline()
            current["digital_worker_type"] = "other"
            with self.assertRaises(publish.PreflightError):
                publish.check_meeting_deadline()
            current["digital_worker_type"] = "m365"
            endpoint = {"agent_endpoint": {"protocol_configuration": {"invocations": {}},
                                           "authorization_schemes": [{"type": "Entra"}]}}
            with patch.dict(publish.os.environ, {"MEETING_COORDINATION_MANUAL_ONLY": "false"}), \
                    patch.object(publish, "foundry_request", side_effect=[current, endpoint]), \
                    patch.object(publish, "authentication"):
                publish.check_meeting_deadline()
            routine.assert_called_once()
        with patch.dict(publish.os.environ, config, clear=True):
            self.assertEqual(publish.build_version_body()["definition"]["environment_variables"]
                             ["MEETING_COORDINATION_MANUAL_ONLY"], "true")

    def test_invalid_graph_assistance_setting_is_rejected(self) -> None:
        for value in ("1", "unexpected"):
            with self.subTest(value=value), patch.dict(
                publish.os.environ, {"MEETING_GRAPH_ASSIST_ENABLED": value}, clear=True
            ):
                with self.assertRaisesRegex(publish.PreflightError, "MEETING_GRAPH_ASSIST_ENABLED"):
                    publish.check_meeting_deadline()

    def test_only_a_completed_native_delivery_on_this_agent_is_readiness_evidence(self) -> None:
        proof = "meeting-wire-check"
        action = {"type": "invoke_agent_invocations_api", "agent_name": "teammate",
                  "input": {"type": "schedule_op", "op": "list",
                            "args": {"owner_id": str(publish.uuid.UUID(int=1, version=4))}}}
        routine = {"name": proof, "updated_at": 200, "authorization": {"identity": "agent"},
                   "triggers": {"deadline": {"type": "timer", "at": 380}}, "action": action}
        run = {"attempt_source": "timer_delivery", "trigger_type": "timer", "trigger_name": "deadline",
               "scheduled_fire_at": 380, "action_type": action["type"], "phase": "completed"}
        cases = (
            (routine, [run], True),
            (routine, [], False),
            (routine, [{**run, "phase": "failed", "error_status_code": 400}], False),
            (routine, [{**run, "attempt_source": "manual_dispatch"}], False),
            (routine, [run, run], False),
            ({**routine, "action": {**action, "agent_name": "another-agent"}}, [run], False),
            ({**routine, "action": {**action, "input": {"type": "schedule_tick"}}}, [run], False),
            ({**routine, "updated_at": 381}, [run], False),
        )
        for definition, runs, allowed in cases:
            with self.subTest(definition=definition, runs=runs):
                foundry = Mock()
                foundry.get.side_effect = [
                    Mock(status_code=200, json=Mock(return_value=definition)),
                    Mock(status_code=200, json=Mock(return_value={"data": runs})),
                ]
                with patch.dict(publish.os.environ, {"MEETING_ROUTINE_VERIFICATION_NAME": proof}):
                    if allowed:
                        publish.check_meeting_routine_evidence(foundry, "https://example.test", "teammate", 150)
                    else:
                        with self.assertRaises(publish.PreflightError):
                            publish.check_meeting_routine_evidence(foundry, "https://example.test", "teammate", 150)


class ActivityProtocolVersionTests(unittest.TestCase):
    """The declared version decides which container path the gateway posts to (troubleshooting #93)."""

    def detect(self, host_source: str) -> str:
        import tempfile

        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "src" / "agent"
            package.mkdir(parents=True)
            (package / "host_agent_server.py").write_text(host_source, encoding="utf-8")
            return publish.detect_activity_protocol_version(Path(root))

    def test_activity_messages_route_means_2_0_0(self) -> None:
        self.assertEqual(self.detect('app.router.add_post("/activity/messages", entry_point)'), "2.0.0")

    def test_api_messages_route_means_v1(self) -> None:
        self.assertEqual(self.detect('app.router.add_post("/api/messages", entry_point)'), "v1")

    def test_version_body_uses_the_chosen_version(self) -> None:
        with patch.dict(publish.os.environ, {**BASE_ENV, "ACTIVITY_PROTOCOL_VERSION": "2.0.0"}, clear=True):
            protocols = publish.build_version_body()["definition"]["container_protocol_versions"]

        self.assertEqual(protocols[0], {"protocol": "activity_protocol", "version": "2.0.0"})

    def test_mail_only_deployment_publishes_invocations(self) -> None:
        env = {
            **BASE_ENV,
            "MAIL_TRIGGER_ENABLED": "true",
            "SCHEDULE_ENABLED": "false",
        }
        with patch.dict(publish.os.environ, env, clear=True):
            version = publish.build_version_body()
            endpoint = publish.agent_endpoint(with_auth_scheme=True)

        protocols = version["definition"]["container_protocol_versions"]
        self.assertIn({"protocol": "invocations", "version": "v1"}, protocols)
        self.assertIn("invocations", endpoint["protocols"])
        self.assertIn("invocations", endpoint["protocol_configuration"])
        self.assertTrue(
            any(
                scheme.get("type") == "Entra"
                for scheme in endpoint["authorization_schemes"]
            )
        )

    def test_explicit_mail_disable_does_not_infer_from_connection(self) -> None:
        env = {
            **BASE_ENV,
            "MAIL_TRIGGER_ENABLED": "false",
            "MAIL_TRIGGER_CONNECTION_ID": "connection-id",
        }
        with patch.dict(publish.os.environ, env, clear=True):
            protocols = publish.container_protocols()
        self.assertNotIn(
            {"protocol": "invocations", "version": "v1"},
            protocols,
        )

    def test_republish_preserves_production_mail_session_when_disabled(
        self,
    ) -> None:
        sessions = [
            {
                "agent_session_id": "logic-app-mail-trigger",
                "status": "active",
                "version_indicator": {"agent_version": "1"},
            },
            {
                "agent_session_id": "chat-session",
                "status": "active",
                "version_indicator": {"agent_version": "1"},
            },
            {
                "agent_session_id": "mail-capability-probe-old",
                "status": "active",
                "version_indicator": {"agent_version": "1"},
            },
        ]
        with (
            patch.dict(
                publish.os.environ,
                {**BASE_ENV, "MAIL_TRIGGER_ENABLED": "false"},
                clear=True,
            ),
            patch.object(publish, "list_sessions", return_value=sessions),
            patch.object(publish, "foundry_request") as request,
        ):
            publish.recycle_stale_sessions(
                "https://example.com",
                "teammate",
                "2",
                delete=False,
            )
        deleted = [
            call.args[1]
            for call in request.call_args_list
            if call.args[0] == "DELETE"
        ]
        self.assertEqual(len(deleted), 1)
        self.assertFalse(any("logic-app-mail-trigger" in value for value in deleted))
        self.assertTrue(any("mail-capability-probe-old" in value for value in deleted))
        self.assertFalse(any("chat-session" in value for value in deleted))

    def test_disabled_mail_does_not_probe_removed_invocations_route(self) -> None:
        with (
            patch.dict(
                publish.os.environ,
                {**BASE_ENV, "MAIL_TRIGGER_ENABLED": "false"},
                clear=True,
            ),
            patch.object(publish, "probe_mail_invocation_contract") as probe,
            patch.object(publish, "recycle_stale_sessions") as recycle,
        ):
            self.assertTrue(
                publish.validate_mail_and_recycle_sessions(
                    "https://example.com",
                    "teammate",
                    "2",
                    delete=False,
                )
            )
        probe.assert_not_called()
        recycle.assert_called_once_with(
            "https://example.com",
            "teammate",
            "2",
            delete=False,
        )

    def test_recycle_all_never_deletes_production_mail_session(self) -> None:
        sessions = [
            {
                "agent_session_id": "logic-app-mail-trigger",
                "status": "active",
                "version_indicator": {"agent_version": "1"},
            }
        ]
        with (
            patch.object(publish, "list_sessions", return_value=sessions),
            patch.object(publish, "foundry_request") as request,
        ):
            publish.recycle_stale_sessions(
                "https://example.com",
                "teammate",
                "2",
                delete=True,
            )
        request.assert_not_called()


class AutopilotPublishBodyTests(unittest.TestCase):
    """A publish without the agent user template lands as an ordinary agent (troubleshooting #91)."""

    PUBLISH_ENV = {
        "DEVELOPER_NAME": "Team", "DEVELOPER_WEBSITE_URL": "https://example.com",
        "DEVELOPER_PRIVACY_URL": "https://example.com/p", "DEVELOPER_TERMS_URL": "https://example.com/t",
    }
    BLUEPRINT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    def body(self, blueprint: str) -> dict:
        with patch.dict(publish.os.environ, self.PUBLISH_ENV, clear=True):
            return publish.build_publish_body("Kai", [], "1.0.0", blueprint)

    def test_template_carries_the_version_blueprint(self) -> None:
        body = self.body(self.BLUEPRINT)
        self.assertTrue(body["useAgenticUserTemplate"])
        self.assertEqual(body["agenticUserTemplate"]["AgentIdentityBlueprintId"], self.BLUEPRINT)
        publish.assert_autopilot_body(body, self.BLUEPRINT)

    def test_missing_or_placeholder_blueprint_is_refused(self) -> None:
        for blueprint in ("", " ", "<blueprint client id of the new version>", "not-a-guid",
                          "00000000-0000-0000-0000-000000000000"):
            with self.assertRaises(SystemExit):
                publish.assert_autopilot_body(self.body(blueprint), blueprint)

    def test_flags_must_be_boolean_true_not_truthy(self) -> None:
        for flag in ("publishAsAutopilot", "useAgenticUserTemplate"):
            for value in (None, False, "true", "false", 1):
                with self.subTest(flag=flag, value=value):
                    body = self.body(self.BLUEPRINT)
                    body[flag] = value
                    with self.assertRaises(SystemExit):
                        publish.assert_autopilot_body(body, self.BLUEPRINT)

    def test_every_template_field_is_required(self) -> None:
        for field in self.body(self.BLUEPRINT)["agenticUserTemplate"]:
            with self.subTest(field=field):
                body = self.body(self.BLUEPRINT)
                del body["agenticUserTemplate"][field]
                with self.assertRaises(SystemExit):
                    publish.assert_autopilot_body(body, self.BLUEPRINT)

    def test_template_from_another_version_is_refused(self) -> None:
        with self.assertRaises(SystemExit):
            publish.assert_autopilot_body(
                self.body(self.BLUEPRINT), "11111111-2222-3333-4444-555555555555"
            )

    def test_non_object_template_is_refused(self) -> None:
        for template in (None, [], "template"):
            body = self.body(self.BLUEPRINT)
            body["agenticUserTemplate"] = template
            with self.assertRaises(SystemExit):
                publish.assert_autopilot_body(body, self.BLUEPRINT)


class PermissionScopeTests(unittest.TestCase):
    def test_publish_requests_work_iq_delegated_scopes_for_agentic_token_exchange(self):
        present = {
            publish.A365_MCP_RESOURCE_APP_ID,
            publish.WORK_IQ_RESOURCE_APP_ID,
        }
        with patch.object(publish, "existing_resource_app_ids", return_value=present):
            scopes = publish.build_permission_scopes()
        work_iq, = [
            item for item in scopes
            if item["resourceAppId"] == publish.WORK_IQ_RESOURCE_APP_ID
        ]
        self.assertEqual(work_iq["scopes"], publish.WORK_IQ_SCOPES)
        agent365, = [
            item for item in scopes
            if item["resourceAppId"] == publish.A365_MCP_RESOURCE_APP_ID
        ]
        self.assertIn(
            "McpServers.OneDriveSharepoint.All", agent365["scopes"]
        )

    def test_publish_refuses_to_omit_the_required_work_iq_resource_app(self):
        with (
            patch.object(
            publish, "existing_resource_app_ids",
            return_value={publish.A365_MCP_RESOURCE_APP_ID},
            ),
            self.assertRaisesRegex(publish.PreflightError, "Work IQ"),
        ):
            publish.build_permission_scopes()


class FoundryRequestTests(unittest.TestCase):
    def test_preview_header_and_template_body_reach_the_transport(self) -> None:
        blueprint = AutopilotPublishBodyTests.BLUEPRINT
        with patch.dict(publish.os.environ, AutopilotPublishBodyTests.PUBLISH_ENV, clear=True):
            body = publish.build_publish_body("Teammate", [], "1.0.0", blueprint)
        response = Mock(ok=True, content=b"{}", status_code=200)
        response.json.return_value = {"teamsAppId": "app", "titleId": "title"}
        with patch.object(publish.authentication(), "get_token", return_value="test-token"):
            with patch.object(publish.requests, "request", return_value=response) as request:
                publish.foundry_request("POST", "https://example.com/agents/teammate/microsoft365/publish", body)
        self.assertEqual(request.call_args.kwargs["headers"]["Foundry-Features"], "DigitalWorker=V1Preview")
        publish.assert_autopilot_body(request.call_args.kwargs["json"], blueprint)

    def test_request_errors_preserve_status_for_fail_closed_lookup(self) -> None:
        response = Mock(ok=False, status_code=403, text="denied")
        with patch.object(publish.authentication(), "get_token", return_value="test-token"):
            with patch.object(publish.requests, "request", return_value=response):
                with self.assertRaises(publish.FoundryRequestError) as caught:
                    publish.foundry_request("GET", "https://example.com/agents/teammate/versions")
        self.assertEqual(caught.exception.status_code, 403)

    def test_mail_probe_uses_and_stops_an_isolated_session(self) -> None:
        invocation = Mock(ok=True, status_code=200, text="")
        invocation.json.return_value = {
            "contract": publish.MAIL_INVOCATION_CONTRACT,
            "implemented": True,
            "types": list(publish.MAIL_INVOCATION_TYPES),
        }
        cleanup = Mock(ok=True, status_code=204, text="")
        auth = Mock()
        auth.get_token.return_value = "token"
        with (
            patch.object(publish, "authentication", return_value=auth),
            patch.object(
                publish.requests,
                "post",
                side_effect=[invocation, cleanup],
            ) as post,
        ):
            publish.probe_mail_invocation_contract(
                "https://example.services.ai.azure.com/api/projects/project",
                "teammate",
            )
        self.assertIn(
            "agent_session_id=mail-capability-probe-",
            post.call_args_list[0].args[0],
        )
        self.assertIn(":stop?api-version=v1", post.call_args_list[1].args[0])


class AutopilotDeploymentFlowTests(unittest.TestCase):
    BLUEPRINT = AutopilotPublishBodyTests.BLUEPRINT

    def setUp(self) -> None:
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.env_path = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "test.env"
        self.stack.enter_context(patch.dict(
            publish.os.environ,
            {**BASE_ENV, **AutopilotPublishBodyTests.PUBLISH_ENV, "AGENT_NAME": "teammate",
             "AGENT_IMAGE_TAG": "test-1",
             "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/project"},
            clear=True,
        ))
        self.stack.enter_context(patch.object(publish, "load_env"))
        self.harness = self.stack.enter_context(patch("check_copilot_harness.require_project"))
        self.preflight = self.stack.enter_context(patch.object(publish, "preflight", return_value=[]))
        auth = Mock()
        self.stack.enter_context(patch.object(publish, "authentication", return_value=auth))
        auth.get_session.return_value.__enter__ = Mock(return_value=auth.get_session.return_value)
        auth.get_session.return_value.__exit__ = Mock(return_value=False)
        self.stack.enter_context(patch.object(publish, "monitoring_plan"))
        self.stack.enter_context(patch.object(publish, "enable_instance_identity"))
        self.roles = self.stack.enter_context(patch.object(publish, "grant_instance_roles"))
        self.project_access = self.stack.enter_context(
            patch.object(publish, "ensure_hosted_agent_project_access")
        )
        self.evaluation = self.stack.enter_context(patch.object(publish, "configure_foundry_evaluation"))
        self.persist = self.stack.enter_context(patch.object(publish, "write_env_value"))
        self.stack.enter_context(patch.object(publish, "recycle_stale_sessions"))
        self.stack.enter_context(patch.object(
            publish.requests, "request", side_effect=AssertionError("no network in unit tests")
        ))
        self.created = {
            "version": "2", "status": "active", "blueprint": {"client_id": self.BLUEPRINT},
            "instance_identity": {"client_id": "identity", "principal_id": "principal"},
        }
        self.existing = {"data": [{"version": "1"}]}
        self.published = {"teamsAppId": "teams-app", "titleId": "title"}
        self.request = self.stack.enter_context(patch.object(
            publish, "foundry_request", side_effect=self.respond
        ))

    def respond(self, method: str, url: str, body: dict | None = None) -> dict:
        if method == "GET" and "/versions?" in url:
            return self.existing
        if method == "POST" and "/versions?" in url:
            return self.created
        if method == "POST" and "/microsoft365/publish?" in url:
            return self.published
        if method == "GET" and "/versions/" in url:
            return self.created
        if method == "GET":
            return {"agent_endpoint": {"authorization_schemes": [{"type": "BotServiceRbac"}]}}
        raise AssertionError(f"Unexpected request: {method} {url}")

    def run_main(self, *args: str) -> int:
        with patch.object(sys, "argv", [str(SCRIPT_PATH), "--env", str(self.env_path), *args]):
            return publish.main()

    def writes(self) -> list:
        return [call for call in self.request.call_args_list if call.args[0] != "GET"]

    def test_monitor_only_repairs_telemetry_without_build_or_republication(self) -> None:
        graph = publish.authentication().get_session.return_value
        graph.get.return_value.json.return_value = {"id": "developer"}
        with (
            patch.dict(publish.os.environ, {"AGENT_OWNER_ID": "developer"}),
            patch.object(publish, "project_managed_identity_principal_id", return_value="project-mi"),
            patch.object(publish, "ensure_app_insights_connection") as repair,
        ):
            self.assertEqual(self.run_main("--monitor-only", "--execute"), 0)
        repair.assert_called_once_with("project-mi", "", execute=True)
        self.request.assert_not_called()
        self.preflight.assert_not_called()
        self.evaluation.assert_not_called()

    def test_enable_tenant_access_requires_approved_publish_and_patches_bot_service_tenant(self) -> None:
        state = {
            "agent_endpoint": {
                "publish_approval_status": "approved",
                "protocols": ["activity", "invocations"],
                "authorization_schemes": [{"type": "BotServiceRbac"}, {"type": "Entra"}],
            }
        }

        def fake_request(method: str, url: str, body: dict | None = None) -> dict:
            if method == "PATCH":
                state["agent_endpoint"] = {**state["agent_endpoint"], **(body or {}).get("agent_endpoint", {})}
            return state

        with patch.object(publish, "foundry_request", side_effect=fake_request) as mocked:
            self.assertEqual(self.run_main("--enable-tenant-access", "--execute"), 0)
        patch_calls = [c for c in mocked.call_args_list if c.args[0] == "PATCH"]
        self.assertEqual(len(patch_calls), 1)
        schemes = patch_calls[0].args[2]["agent_endpoint"]["authorization_schemes"]
        self.assertEqual(schemes, [{"type": "BotServiceTenant"}, {"type": "Entra"}])

    def test_normal_execution_always_creates_and_publishes_autopilot(self) -> None:
        self.assertEqual(self.run_main("--execute"), 0)
        receipt = json.loads((self.env_path.parent / "autopilot-publication.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["version"], "2")
        self.assertEqual(receipt["blueprintClientId"], self.BLUEPRINT)
        self.project_access.assert_called_once_with()
        version_call, publish_call = self.writes()
        publish.assert_autopilot_version_body(version_call.args[2])
        publish.assert_autopilot_body(publish_call.args[2], self.BLUEPRINT)
        self.assertIn("/microsoft365/publish?", publish_call.args[1])

    def test_legacy_publication_does_not_overwrite_access_boundary(self) -> None:
        self.request.side_effect = None
        self.request.return_value = {
            "agent_endpoint": {"authorization_schemes": [{"type": "AccessBoundary"}]},
        }
        for args in ((), ("--container-only", "--confirm-existing-template")):
            with self.subTest(args=args):
                self.assertEqual(self.run_main("--execute", *args), 1)
        self.assertEqual(self.writes(), [])
        self.project_access.assert_not_called()

    def test_mail_probe_failure_preserves_old_session(self) -> None:
        stale = {
            "agent_session_id": publish.MAIL_PRODUCTION_SESSION,
            "status": "active",
            "version_indicator": {"agent_version": "1"},
        }
        with (
            patch.dict(
                publish.os.environ,
                {"MAIL_TRIGGER_ENABLED": "true"},
            ),
            patch.object(publish, "ensure_invocations"),
            patch.object(
                publish,
                "list_sessions",
                return_value=[stale],
            ),
            patch.object(
                publish,
                "probe_mail_invocation_contract",
                side_effect=publish.PreflightError("handler unavailable"),
            ),
            patch.object(publish, "recycle_stale_sessions") as recycle,
        ):
            self.assertEqual(self.run_main("--execute"), 1)
        recycle.assert_not_called()
        self.assertEqual(len(self.writes()), 2)

    def test_tampered_version_is_blocked_before_writes(self) -> None:
        with patch.object(publish, "build_version_body", return_value={"digital_worker_type": "ordinary"}):
            with self.assertRaises(SystemExit):
                self.run_main("--execute")
        self.assertEqual(self.writes(), [])

    def test_missing_blueprint_stops_before_roles_and_publish(self) -> None:
        self.created["blueprint"] = {}
        with self.assertRaises(SystemExit):
            self.run_main("--execute")
        self.assertEqual(len(self.writes()), 1)
        self.roles.assert_not_called()
        self.evaluation.assert_not_called()
        self.persist.assert_not_called()

    def test_active_polled_version_supplies_the_blueprint(self) -> None:
        pending = {"version": "2", "status": "creating"}
        original = self.respond
        self.request.side_effect = lambda method, url, body=None: (
            pending if method == "POST" and "/versions?" in url else original(method, url, body)
        )
        self.assertEqual(self.run_main("--execute"), 0)
        publish.assert_autopilot_body(self.writes()[-1].args[2], self.BLUEPRINT)

    def test_tampered_publish_is_blocked_before_publish_request(self) -> None:
        with patch.object(publish, "build_publish_body", return_value={"publishAsAutopilot": True}):
            with self.assertRaises(SystemExit):
                self.run_main("--execute")
        self.assertEqual(len(self.writes()), 1)

    def test_container_only_requires_explicit_existing_template_confirmation(self) -> None:
        with self.assertRaises(SystemExit):
            self.run_main("--execute", "--container-only")
        self.preflight.assert_not_called()
        self.assertEqual(self.writes(), [])

    def test_container_only_cannot_be_the_first_deployment(self) -> None:
        self.existing = {"data": []}
        self.assertEqual(
            self.run_main("--execute", "--container-only", "--confirm-existing-template"), 1
        )
        self.assertEqual(self.writes(), [])

    def test_confirmed_existing_template_can_update_container_without_publish(self) -> None:
        self.assertEqual(
            self.run_main("--execute", "--container-only", "--confirm-existing-template"), 0
        )
        self.assertEqual(len(self.writes()), 1)
        publish.assert_autopilot_version_body(self.writes()[0].args[2])

    def test_missing_publish_identifiers_does_not_persist_app_version(self) -> None:
        self.published = {}
        with self.assertRaises(SystemExit):
            self.run_main("--execute")
        self.assertFalse(any(call.args[1] == "TEAMS_APP_VERSION" for call in self.persist.call_args_list))

    def test_check_and_dry_run_never_write(self) -> None:
        self.assertEqual(self.run_main("--check"), 0)
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.writes(), [])

    def test_check_and_publish_refuse_stale_graph_recovery_code(self) -> None:
        package = self.env_path.parent / "src" / "agent"
        package.mkdir(parents=True)
        (package / "host_agent_server.py").touch()
        (package / "mail_writes.py").write_text("async def send_with_graph():\n    pass\n", encoding="utf-8")
        self.assertEqual(self.run_main("--check"), 1)
        self.assertEqual(self.run_main("--execute"), 1)
        self.preflight.assert_not_called()
        self.assertEqual(self.writes(), [])

    def test_check_requires_publish_metadata_before_build(self) -> None:
        with patch.dict(publish.os.environ, {"DEVELOPER_NAME": ""}):
            self.assertEqual(self.run_main("--check"), 1)

        self.assertEqual(self.writes(), [])

    def test_publish_requires_an_explicit_display_name(self) -> None:
        previous = publish.os.environ.pop("AGENT_DISPLAY_NAME", None)
        try:
            self.assertEqual(self.run_main("--execute"), 1)
        finally:
            if previous is not None:
                publish.os.environ["AGENT_DISPLAY_NAME"] = previous
        self.assertEqual(self.writes(), [])

    def test_lookup_permission_failure_is_not_treated_as_first_deployment(self) -> None:
        self.request.side_effect = publish.FoundryRequestError("GET", "url", 403, "denied")
        with self.assertRaises(publish.FoundryRequestError):
            self.run_main("--execute")
        self.assertEqual(self.writes(), [])

    def test_lookup_not_found_allows_initial_full_publish(self) -> None:
        original = self.respond
        def respond(method: str, url: str, body: dict | None = None) -> dict:
            if method == "GET" and "/versions?" in url:
                raise publish.FoundryRequestError(method, url, 404, "not found")
            return original(method, url, body)
        self.request.side_effect = respond
        self.assertEqual(self.run_main("--execute"), 0)
        self.assertEqual(len(self.writes()), 2)


class PreflightLicenseTests(unittest.TestCase):
    """The Autopilot agent user gets Frontier for Autopilot after hire, not an Agent 365 seat."""

    def test_preflight_does_not_check_agent_365_seats(self) -> None:
        env = {
            **BASE_ENV,
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/project",
            "AGENT_NAME": "teammate",
        }
        with patch.dict(publish.os.environ, env, clear=True):
            with patch.object(publish, "build_permission_scopes", return_value=[]):
                with patch.object(publish, "assert_image_deployment_exists"):
                    with patch.object(
                        publish, "graph_get", side_effect=AssertionError("preflight must not query licenses")
                    ) as graph_get:
                        publish.preflight("Kai")

        graph_get.assert_not_called()

    def test_explicit_azure_provider_verifies_the_reused_deployment(self) -> None:
        env = {
            **BASE_ENV,
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/project",
            "AGENT_NAME": "teammate",
            "COPILOT_MODEL_PROVIDER": "azure",
            "AUTOPILOT_MODEL_DEPLOYMENT": "gpt-chat-existing",
            "EVALUATION_JUDGE_DEPLOYMENT": "gpt-chat-existing",
        }
        with (
            patch.dict(publish.os.environ, env, clear=True),
            patch.object(publish, "build_permission_scopes", return_value=[]),
            patch.object(publish, "assert_image_deployment_exists"),
            patch.object(publish, "assert_model_deployment_exists") as verify,
        ):
            publish.preflight("Kai")

        verify.assert_called_once_with(
            "gpt-chat-existing",
            label="Azure 主モデル",
            expected_format="OpenAI",
            guidance="既存の Azure OpenAI deployment 名を確認してください",
            allow_model_alias=True,
        )

    def test_anthropic_preflight_verifies_primary_and_openai_judge(self) -> None:
        env = {
            **BASE_ENV,
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/project",
            "AGENT_NAME": "teammate",
            "COPILOT_MODEL_PROVIDER": "anthropic",
            "AUTOPILOT_MODEL_DEPLOYMENT": "claude-opus-5-5",
            "EVAL_JUDGE_DEPLOYMENT": "gpt-judge",
        }
        with (
            patch.dict(publish.os.environ, env, clear=True),
            patch.object(publish, "build_permission_scopes", return_value=[]),
            patch.object(publish, "assert_image_deployment_exists"),
            patch.object(publish, "assert_model_deployment_exists") as verify,
        ):
            publish.preflight("Kai")

        self.assertEqual(
            verify.call_args_list,
            [
                unittest.mock.call(
                    "claude-opus-5-5",
                    label="Claude 主モデル",
                    expected_format="Anthropic",
                    guidance="Marketplace 条件を確認し、Claude deployment を先に作成してください",
                ),
                unittest.mock.call(
                    "gpt-judge",
                    label="評価モデル",
                    expected_format="OpenAI",
                    guidance="prepare_first_stage.py で OpenAI evaluation deployment を作成してください",
                    allow_model_alias=True,
                ),
            ],
        )

    def test_anthropic_preflight_requires_an_openai_judge(self) -> None:
        env = {
            **BASE_ENV,
            "FOUNDRY_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/project",
            "AGENT_NAME": "teammate",
            "COPILOT_MODEL_PROVIDER": "anthropic",
            "AUTOPILOT_MODEL_DEPLOYMENT": "claude-opus-5-5",
        }
        with (
            patch.dict(publish.os.environ, env, clear=True),
            patch.object(publish, "build_permission_scopes", return_value=[]),
            patch.object(publish, "assert_model_deployment_exists"),
            patch.object(publish, "assert_image_deployment_exists"),
        ):
            with self.assertRaisesRegex(publish.PreflightError, "EVAL_JUDGE_DEPLOYMENT"):
                publish.preflight("Kai")

    def test_preflight_refuses_missing_claimtoken_schema(self) -> None:
        env = {
            **BASE_ENV,
            "DATAVERSE_URL": "https://example.crm.dynamics.com",
            "PUBLISHER_PREFIX": "sample",
        }
        result = Mock(returncode=3, stdout="missing columns", stderr="")
        with (
            patch.dict(publish.os.environ, env, clear=True),
            patch.object(publish.subprocess, "run", return_value=result) as run,
            self.assertRaisesRegex(publish.PreflightError, "claimtoken"),
        ):
            publish.assert_evaluation_queue_schema(Path("test.env"))
        self.assertIn("--check", run.call_args.args[0])
        self.assertIn("setup_evaluation_dataverse.py", run.call_args.args[0][1])

    """A missing deployment must stop the publish, not surface as a refusal in Teams."""

    def run_check(self, status: int, payload: dict | None = None) -> None:
        response = Mock()
        response.status_code = status
        response.ok = 200 <= status < 300
        response.text = ""
        response.json.return_value = payload or {}
        with patch.dict(publish.os.environ, {**BASE_ENV, "IMAGE_MODEL_DEPLOYMENT": "gpt-image-2"}, clear=True):
            with patch.object(publish.authentication(), "get_token", return_value="token"):
                with patch.object(publish.requests, "get", return_value=response):
                    publish.assert_image_deployment_exists()

    def test_missing_deployment_raises(self) -> None:
        with self.assertRaises(publish.PreflightError) as caught:
            self.run_check(404)

        self.assertIn("provision_image_model.py", str(caught.exception))

    def test_unfinished_deployment_raises(self) -> None:
        with self.assertRaises(publish.PreflightError):
            self.run_check(200, {"properties": {"provisioningState": "Creating"}})

    def test_succeeded_deployment_passes(self) -> None:
        self.run_check(
            200, {
                "properties": {
                    "provisioningState": "Succeeded",
                    "model": {"name": "gpt-image-2", "format": "OpenAI"},
                }
            }
        )

    def test_account_level_chat_model_alias_is_accepted(self) -> None:
        arm_response = Mock(status_code=404, ok=False, text="")
        model_response = Mock(status_code=200, ok=True, text="")
        model_response.json.return_value = {
            "data": [{
                "id": "gpt-chat-existing",
                "status": "succeeded",
                "capabilities": {"inference": True, "chat_completion": True},
            }]
        }
        session = Mock()
        session.get.return_value = model_response
        env = {
            **BASE_ENV,
            "FOUNDRY_PROJECT_ENDPOINT": (
                "https://example.services.ai.azure.com/api/projects/project"
            ),
        }
        with (
            patch.dict(publish.os.environ, env, clear=True),
            patch.object(publish.authentication(), "get_token", return_value="token"),
            patch.object(publish.requests, "get", return_value=arm_response),
            patch.object(publish.authentication(), "get_session", return_value=session),
        ):
            publish.assert_model_deployment_exists(
                "gpt-chat-existing",
                label="Azure 主モデル",
                expected_format="OpenAI",
                guidance="existing deployment or model alias required",
                allow_model_alias=True,
            )

        session.get.assert_called_once_with(
            "https://example.services.ai.azure.com/openai/v1/models", timeout=60
        )

    def test_account_level_model_catalog_retries_transient_unauthorized(self) -> None:
        arm_response = Mock(status_code=404, ok=False, text="")
        denied = Mock(status_code=401, ok=False, text="transient")
        accepted = Mock(status_code=200, ok=True, text="")
        accepted.json.return_value = {
            "data": [{
                "id": "gpt-chat-existing",
                "status": "succeeded",
                "capabilities": {"inference": True, "chat_completion": True},
            }]
        }
        session = Mock()
        session.get.side_effect = [denied, accepted]
        env = {
            **BASE_ENV,
            "FOUNDRY_PROJECT_ENDPOINT": (
                "https://example.services.ai.azure.com/api/projects/project"
            ),
        }
        with (
            patch.dict(publish.os.environ, env, clear=True),
            patch.object(publish.authentication(), "get_token", return_value="token"),
            patch.object(publish.requests, "get", return_value=arm_response),
            patch.object(publish.authentication(), "get_session", return_value=session),
            patch.object(publish.time, "sleep") as sleep,
        ):
            publish.assert_model_deployment_exists(
                "gpt-chat-existing",
                label="Azure 主モデル",
                expected_format="OpenAI",
                guidance="existing deployment or model alias required",
                allow_model_alias=True,
            )

        self.assertEqual(session.get.call_count, 2)
        sleep.assert_called_once_with(5)

    def test_unset_deployment_skips_the_call(self) -> None:
        with patch.dict(publish.os.environ, BASE_ENV, clear=True):
            with patch.object(publish.requests, "get", side_effect=AssertionError("must not call ARM")):
                publish.assert_image_deployment_exists()


class InstanceRoleTests(unittest.TestCase):
    """The image API is served by the account, so the project-scoped grant is not enough."""

    def granted_scopes(self, extra: dict[str, str]) -> tuple[list[tuple[str, str]], str]:
        calls: list[tuple[str, str]] = []
        with patch.dict(publish.os.environ, {**BASE_ENV, **extra}, clear=True):
            with patch.object(publish, "grant_role", side_effect=lambda _p, role, scope: calls.append((role, scope))):
                publish.grant_instance_roles("principal")
            account = publish.account_scope()
        return calls, account

    def test_account_scope_is_granted_for_image_generation(self) -> None:
        calls, account = self.granted_scopes({"IMAGE_MODEL_DEPLOYMENT": "gpt-image-2"})

        self.assertIn(("Foundry User", account), calls)

    def test_account_scope_is_skipped_without_image_generation(self) -> None:
        calls, account = self.granted_scopes({})

        self.assertEqual([scope for _role, scope in calls], [f"{account}/projects/proj-test"])

    def test_foundry_user_role_falls_back_to_azure_ai_user(self) -> None:
        definitions = [Mock(), Mock(status_code=200)]
        definitions[0].status_code = 200
        definitions[0].raise_for_status.return_value = None
        definitions[0].json.return_value = {"value": []}
        definitions[1].raise_for_status.return_value = None
        definitions[1].json.return_value = {
            "value": [{"id": "/subscriptions/test/providers/"
                              "Microsoft.Authorization/roleDefinitions/legacy-user"}]
        }
        response = Mock(status_code=201, text="")
        scope = (
            "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/"
            "providers/Microsoft.CognitiveServices/accounts/acct-test/projects/proj-test"
        )
        with (
            patch.dict(publish.os.environ, BASE_ENV, clear=True),
            patch.object(publish.authentication(), "get_token", return_value="token"),
            patch.object(publish.requests, "get", side_effect=definitions) as get,
            patch.object(publish.requests, "put", return_value=response) as put,
        ):
            publish.grant_role("principal", "Foundry User", scope)

        self.assertEqual(get.call_count, 2)
        self.assertIn("roleName eq 'Foundry User'", get.call_args_list[0].args[0])
        self.assertIn("roleName eq 'Azure AI User'", get.call_args_list[1].args[0])
        role_id = put.call_args.kwargs["json"]["properties"]["roleDefinitionId"]
        self.assertTrue(role_id.endswith("/roleDefinitions/legacy-user"))


class ProjectRuntimeAccessTests(unittest.TestCase):
    def test_project_identity_gets_platform_roles_before_hosted_agent_creation(self) -> None:
        registry = "/subscriptions/test/resourceGroups/rg/providers/Microsoft.ContainerRegistry/registries/acr"
        with (
            patch.dict(publish.os.environ, BASE_ENV, clear=True),
            patch.object(publish, "project_managed_identity_principal_id", return_value="project-mi"),
            patch.object(publish, "configured_registry_scope", return_value=registry),
            patch.object(publish, "grant_role") as grant,
            patch.object(publish, "ensure_app_insights_connection") as monitor,
        ):
            account = publish.account_scope()
            self.assertEqual(publish.ensure_hosted_agent_project_access(), "project-mi")

        grant.assert_any_call("project-mi", "Foundry User", account)
        grant.assert_any_call("project-mi", "AcrPull", registry)
        monitor.assert_called_once_with("project-mi", "")

    def test_existing_api_key_telemetry_connection_is_converted_to_managed_identity(self) -> None:
        project = "/subscriptions/test/providers/Microsoft.CognitiveServices/accounts/a/projects/p"
        connection = {
            "id": f"{project}/connections/telemetry",
            "properties": {
                "category": "AppInsights",
                "authType": "ApiKey",
                "isSharedToAll": False,
                "isDefault": True,
                "target": "/subscriptions/test/resourceGroups/rg/providers/Microsoft.Insights/components/insights",
                "metadata": {"displayName": "telemetry"},
            },
        }
        updated = {**connection, "properties": {**connection["properties"], "authType": "ProjectManagedIdentity"}}
        arm = Mock()
        arm.__enter__ = Mock(return_value=arm)
        arm.__exit__ = Mock(return_value=False)
        with (
            patch.object(publish, "project_scope", return_value=project),
            patch.object(publish, "select_connection", side_effect=[connection, updated]),
            patch.object(publish.authentication(), "get_session", return_value=arm),
            patch.object(publish.Destination, "from_component", return_value=(None, {"ConnectionString": "sample"})),
            patch.object(publish.Destination, "from_project",
                         return_value=Mock(component_id=connection["properties"]["target"])),
            patch.object(publish, "grant_role") as grant,
        ):
            publish.ensure_app_insights_connection("project-mi")

        body = arm.put.call_args.kwargs["json"]
        self.assertEqual(body["properties"]["authType"], "ProjectManagedIdentity")
        self.assertEqual(body["properties"]["target"], connection["properties"]["target"])
        self.assertTrue(body["properties"]["isDefault"])
        self.assertEqual(
            [call.args for call in grant.call_args_list],
            [
                ("project-mi", role, connection["properties"]["target"])
                for role in publish.FOUNDRY_MONITORING_ROLES
            ],
        )

    def test_monitoring_create_requires_an_explicit_workspace_based_target_and_does_not_replace_other_connections(self):
        project = "/subscriptions/test/providers/Microsoft.CognitiveServices/accounts/a/projects/p"
        component = "/subscriptions/test/resourceGroups/rg/providers/Microsoft.Insights/components/sample"
        arm = Mock()
        with (
            patch.object(publish, "select_connection", return_value=None),
            patch.object(publish.Destination, "from_component",
                         return_value=(None, {"ConnectionString": "sample"})) as resolve,
        ):
            with self.assertRaisesRegex(publish.PreflightError, "未接続"):
                publish.monitoring_plan(arm, project, "")
            arm.get.return_value.status_code = 200
            with self.assertRaisesRegex(publish.PreflightError, "上書きしません"):
                publish.monitoring_plan(arm, project, component)
            arm.get.return_value.status_code = 404
            action, resource, properties = publish.monitoring_plan(arm, project, component)
        self.assertEqual(action, "create")
        self.assertEqual(resource, f"{project}/connections/telemetry")
        self.assertEqual(properties["target"], component)
        self.assertFalse(properties["isSharedToAll"])
        resolve.assert_called_once_with(arm, component)
        arm.put.assert_not_called()


class FoundryEvaluationAutoconfigurationTests(unittest.TestCase):
    def test_publish_invokes_scheduled_evaluation_setup(self) -> None:
        env_path = Path("publish.env")
        completed = Mock(returncode=0)

        with patch.object(publish.subprocess, "run", return_value=completed) as run:
            publish.configure_foundry_evaluation(env_path)

        command = run.call_args.args[0]
        self.assertIn(str(Path(publish.__file__).with_name("setup_foundry_evaluation.py")), command)
        self.assertIn("--execute", command)
        self.assertEqual(command[command.index("--mode") + 1], "scheduled")
        self.assertEqual(command[command.index("--env") + 1], str(env_path))

    def test_publish_fails_when_evaluation_setup_fails(self) -> None:
        with patch.object(publish.subprocess, "run", return_value=Mock(returncode=1)):
            with self.assertRaises(publish.PreflightError):
                publish.configure_foundry_evaluation(Path("publish.env"))

    def test_evaluation_retries_only_project_identity_propagation(self) -> None:
        transient = Mock(
            returncode=1,
            stdout="",
            stderr="The project managed identity could not access the project: retry later",
        )
        succeeded = Mock(returncode=0, stdout="ok\n", stderr="")
        with (
            patch.object(publish.subprocess, "run", side_effect=[transient, succeeded]) as run,
            patch.object(publish.time, "sleep") as sleep,
        ):
            publish.configure_foundry_evaluation(Path("publish.env"))

        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(30)


if __name__ == "__main__":
    unittest.main()
