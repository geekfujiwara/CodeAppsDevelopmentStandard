"""Unit tests for the generic Logic Apps mail trigger plan."""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "provision_mail_trigger.py"
SPEC = importlib.util.spec_from_file_location("provision_mail_trigger", SCRIPT)
provision = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(provision)

TEMPLATE = (
    SCRIPT.parent.parent
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "mail_invocations.py"
)
MAIL_SPEC = importlib.util.spec_from_file_location("mail_invocations", TEMPLATE)
mail_invocations = importlib.util.module_from_spec(MAIL_SPEC)
assert MAIL_SPEC.loader is not None
MAIL_SPEC.loader.exec_module(mail_invocations)

ENV = {
    "AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000001",
    "AZURE_RESOURCE_GROUP": "rg-example",
    "AZURE_LOCATION": "japaneast",
    "AZURE_AI_ACCOUNT": "account-example",
    "AZURE_AI_PROJECT": "project-example",
    "FOUNDRY_PROJECT_ENDPOINT": (
        "https://example.services.ai.azure.com/api/projects/project-example"
    ),
    "AGENT_NAME": "agent-example",
    "MAIL_TRIGGER_CONNECTION_ID": (
        "/subscriptions/00000000-0000-0000-0000-000000000001/"
        "resourceGroups/rg-example/providers/Microsoft.Web/connections/office365"
    ),
}


class ApprovalPlanTests(unittest.TestCase):
    def definition(self):
        return provision.workflow_definition(
            location="japaneast",
            connection_id=ENV["MAIL_TRIGGER_CONNECTION_ID"],
            mailbox="trade@example.com",
            folder_id="Inbox",
            reply_to="trade@example.com",
        )

    @patch.dict(os.environ, ENV, clear=True)
    def test_arm_and_foundry_use_shared_auth_helper(self):
        response = Mock()
        auth = Mock()
        auth.get_token.side_effect = ["arm-token", "foundry-token"]
        with (
            patch.object(
                provision,
                "authentication",
                return_value=auth,
            ),
            patch.object(
                provision.requests,
                "request",
                return_value=response,
            ) as request,
        ):
            self.assertIs(provision.arm("GET", "/subscriptions/test"), response)
            self.assertEqual(provision.foundry_token(), "foundry-token")
        self.assertEqual(
            [call.args[0] for call in auth.get_token.call_args_list],
            [provision.ARM_SCOPE, provision.FOUNDRY_SCOPE],
        )
        self.assertEqual(
            request.call_args.kwargs["headers"]["Authorization"],
            "Bearer arm-token",
        )

    @patch.dict(os.environ, ENV, clear=True)
    def test_plan_hash_covers_cloud_target(self):
        first = provision.deployment_plan("mail-one", self.definition())
        second = provision.deployment_plan("mail-two", self.definition())
        self.assertNotEqual(
            provision.canonical_plan(first)[1],
            provision.canonical_plan(second)[1],
        )
        with patch.dict(os.environ, {"AZURE_RESOURCE_GROUP": "rg-other"}):
            other_scope = provision.deployment_plan("mail-one", self.definition())
        self.assertNotEqual(
            provision.canonical_plan(first)[1],
            provision.canonical_plan(other_scope)[1],
        )
        with patch.object(provision, "INVOKER_ROLES", ("Owner",)):
            other_role = provision.deployment_plan("mail-one", self.definition())
        self.assertNotEqual(
            provision.canonical_plan(first)[1],
            provision.canonical_plan(other_role)[1],
        )

    def test_workflow_is_prepared_disabled(self):
        with patch.dict(os.environ, ENV, clear=True):
            definition = self.definition()
        self.assertEqual(definition["properties"]["state"], "Disabled")
        trigger = definition["properties"]["definition"]["triggers"][
            "When_shared_mailbox_email_arrives"
        ]
        self.assertNotIn("hasAttachments", trigger["inputs"]["queries"])
        self.assertEqual(trigger["inputs"]["queries"]["folderId"], "Inbox")
        self.assertNotIn("folderPath", trigger["inputs"]["queries"])
        self.assertTrue(trigger["inputs"]["queries"]["includeAttachments"])
        delivery = definition["properties"]["definition"]["actions"][
            "For_each_queued_mail"
        ]["actions"]["Process_when_safe"]["actions"]
        self.assertEqual(
            delivery["Mark_delivery_unknown"]["runAfter"],
            {"Send_shared_mail": ["Failed", "TimedOut"]},
        )
        self.assertEqual(
            delivery["Mark_claim_unknown"]["runAfter"],
            {"Claim_exact_operation": ["Failed", "TimedOut"]},
        )
        self.assertEqual(
            delivery["Terminate_claim_unknown"]["runAfter"],
            {"Mark_claim_unknown": ["Succeeded"]},
        )
        self.assertEqual(
            delivery["Terminate_claim_unknown"]["inputs"]["runStatus"],
            "Failed",
        )
        self.assertEqual(
            delivery["Record_unknown_delivery"]["runAfter"],
            {"Send_shared_mail": ["Failed", "TimedOut"]},
        )
        self.assertEqual(
            definition["properties"]["definition"]["actions"][
                "For_each_queued_mail"
            ]["foreach"],
            provision.hosted_agent_queue_expression("Invoke_hosted_agent"),
        )
        provision.require_mail_trigger_contract(definition)

    def test_workflow_rejects_unwrapped_hosted_agent_queue_access(self):
        with patch.dict(os.environ, ENV, clear=True):
            definition = self.definition()
        actions = definition["properties"]["definition"]["actions"]
        actions["For_each_queued_mail"]["foreach"] = (
            "@body('Invoke_hosted_agent')?['queued']"
        )
        with self.assertRaisesRegex(RuntimeError, r"base64 \$content"):
            provision.require_mail_trigger_contract(definition)

    @patch.dict(os.environ, ENV, clear=True)
    def test_probe_uses_a_different_session_from_production(self):
        production = provision.agent_url()
        probe = provision.agent_url("mail-capability-probe-test")
        self.assertIn("agent_session_id=logic-app-mail-trigger", production)
        self.assertIn("agent_session_id=mail-capability-probe-test", probe)
        self.assertNotEqual(production, probe)

    @patch.dict(os.environ, ENV, clear=True)
    def test_enable_receipt_binds_principal_role_and_plan(self):
        definition = self.definition()
        plan = provision.deployment_plan("mail-one", definition)
        plan_hash = provision.canonical_plan(plan)[1]
        assignment = {
            "assignmentPath": (
                f"{plan['target']['foundryProjectScope']}/providers/"
                "Microsoft.Authorization/roleAssignments/test-assignment"
            ),
            "scope": plan["target"]["foundryProjectScope"],
            "roleName": provision.INVOKER_ROLES[0],
            "roleDefinitionId": (
                f"{plan['target']['foundryProjectScope']}/providers/"
                "Microsoft.Authorization/roleDefinitions/test-role"
            ),
            "principalId": "principal-example",
        }
        receipt = provision.preparation_receipt(
            name="mail-one",
            plan_hash=plan_hash,
            assignment=assignment,
            workflow_etag='"1"',
        )
        receipt_hash = provision.canonical_plan(receipt)[1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            path.write_text(
                json.dumps(receipt),
                encoding="utf-8",
            )
            with (
                patch.object(provision, "validate_receipt_role"),
                patch.object(provision, "require_role_readback"),
            ):
                loaded = provision.require_preparation_receipt(
                    path,
                    name="mail-one",
                    plan=plan,
                    plan_hash=plan_hash,
                    expected_hash=receipt_hash,
                )
            self.assertEqual(loaded["principalId"], assignment["principalId"])
            with self.assertRaisesRegex(RuntimeError, "receipt hash"):
                provision.require_preparation_receipt(
                    path,
                    name="mail-one",
                    plan=plan,
                    plan_hash=plan_hash,
                    expected_hash="tampered",
                )

    @patch.dict(os.environ, ENV, clear=True)
    def test_session_clear_allows_new_logic_app_identity(self):
        deleted = Mock(ok=True, status_code=204, text="")
        with (
            patch.object(provision, "foundry_token", return_value="token"),
            patch.object(
                provision.requests,
                "delete",
                return_value=deleted,
            ) as request,
        ):
            provision.clear_production_session()
        url = request.call_args.args[0]
        self.assertIn("/sessions/logic-app-mail-trigger?", url)

    @patch.dict(os.environ, ENV, clear=True)
    def test_registers_logic_provider_before_workflow_write(self):
        registering = Mock(status_code=200)
        registering.json.return_value = {"registrationState": "Registering"}
        registered = Mock(status_code=200)
        registered.json.return_value = {"registrationState": "Registered"}
        write = Mock(status_code=200)
        with (
            patch.object(
                provision,
                "arm",
                side_effect=[registering, write, registered],
            ),
            patch.object(provision.time, "sleep"),
        ):
            provision.ensure_logic_provider()

    @patch.dict(os.environ, ENV, clear=True)
    def test_session_clear_waits_for_active_runs(self):
        completed_first_page = Mock(status_code=200)
        completed_first_page.json.return_value = {
            "value": [
                {"properties": {"status": "Succeeded"}}
                for _ in range(50)
            ],
            "nextLink": (
                "https://management.azure.com/subscriptions/test/"
                "providers/Microsoft.Logic/workflows/mail-one/runs?skip=50"
            ),
        }
        running_second_page = Mock(status_code=200)
        running_second_page.json.return_value = {
            "value": [{"properties": {"status": "Running"}}]
        }
        drained_first_page = Mock(status_code=200)
        drained_first_page.json.return_value = {"value": []}
        with (
            patch.object(
                provision,
                "arm",
                side_effect=[
                    completed_first_page,
                    running_second_page,
                    drained_first_page,
                ],
            ),
            patch.object(provision.time, "sleep"),
        ):
            provision.wait_for_workflow_drain("mail-one")

    @patch.dict(os.environ, ENV, clear=True)
    def test_existing_role_assignment_uses_actual_resource_id(self):
        role_id = (
            f"{provision.project_scope()}/providers/"
            "Microsoft.Authorization/roleDefinitions/consumer"
        )
        existing_id = (
            f"{provision.project_scope()}/providers/"
            "Microsoft.Authorization/roleAssignments/existing-assignment"
        )
        role_response = Mock(
            ok=True,
            status_code=200,
            text="",
        )
        role_response.json.return_value = {
            "value": [
                {
                    "id": role_id,
                    "name": provision.INVOKER_ROLES[0],
                }
            ]
        }
        conflict = Mock(ok=False, status_code=409, text="RoleAssignmentExists")
        listed = Mock(ok=True, status_code=200, text="")
        listed.json.return_value = {
            "value": [
                {
                    "id": existing_id,
                    "properties": {
                        "principalId": "principal-example",
                        "roleDefinitionId": role_id,
                    },
                }
            ]
        }
        with patch.object(
            provision,
            "arm",
            side_effect=[role_response, conflict, listed],
        ):
            assignment = provision.grant_invoker_role(
                "principal-example"
            )
        self.assertEqual(
            assignment["assignmentPath"],
            f"{existing_id}?api-version=2022-04-01",
        )


class MailInvocationContractTests(unittest.IsolatedAsyncioTestCase):
    def test_missing_handler_reports_not_implemented(self):
        result = mail_invocations.capabilities(None)
        self.assertFalse(result["implemented"])
        self.assertEqual(result["contract"], provision.MAIL_INVOCATION_CONTRACT)

    def test_probe_session_prefix_is_explicit(self):
        self.assertTrue(
            mail_invocations.is_capability_probe_session(
                "mail-capability-probe-123"
            )
        )
        self.assertFalse(
            mail_invocations.is_capability_probe_session(
                "logic-app-mail-trigger"
            )
        )

    async def test_dispatches_both_approved_types(self):
        calls = []

        class Handler:
            async def handle_trade_mail_event(self, mail):
                calls.append(("event", mail))
                return {"queued": []}

            async def handle_trade_mail_delivery(self, delivery):
                calls.append(("delivery", delivery))
                return {"status": "accepted"}

        handler = Handler()
        self.assertTrue(mail_invocations.capabilities(handler)["implemented"])
        self.assertEqual(
            await mail_invocations.dispatch(
                handler,
                mail_invocations.EVENT_TYPE,
                {"mail": {"id": "m1"}},
            ),
            {"queued": []},
        )
        self.assertEqual(
            await mail_invocations.dispatch(
                handler,
                mail_invocations.DELIVERY_TYPE,
                {"delivery": {"outcome": "accepted"}},
            ),
            {"status": "accepted"},
        )
        self.assertEqual(
            calls,
            [
                ("event", {"id": "m1"}),
                ("delivery", {"outcome": "accepted"}),
            ],
        )

    async def test_dispatches_graph_poll_transport_types(self):
        calls = []

        class Handler:
            async def handle_trade_mail_poll(self, payload):
                calls.append(("poll", payload))
                return {"graphUrl": "https://graph.example.invalid/delta"}

            async def handle_trade_mail_graph_page(self, payload):
                calls.append(("page", payload))
                return {"queued": []}

            async def handle_trade_mail_delivery(self, delivery):
                calls.append(("delivery", delivery))
                return {"accepted": True}

        handler = Handler()
        capability = mail_invocations.capabilities(handler)
        self.assertTrue(capability["implemented"])
        self.assertIn(mail_invocations.POLL_TYPE, capability["types"])
        self.assertIn(mail_invocations.GRAPH_PAGE_TYPE, capability["types"])
        self.assertEqual(
            await mail_invocations.dispatch(
                handler,
                mail_invocations.GRAPH_PAGE_TYPE,
                {"poll": {}, "page": {}},
            ),
            {"queued": []},
        )
        self.assertEqual(calls[0][0], "page")


if __name__ == "__main__":
    unittest.main()
