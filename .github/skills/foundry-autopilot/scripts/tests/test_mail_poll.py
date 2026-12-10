"""Unit tests for direct-agent Logic Apps Graph mail transport."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "provision_mail_poll.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("provision_mail_poll", SCRIPT)
provision = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(provision)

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
    "MAIL_POLL_AGENT_MAILBOX_UPN": "agent@example.com",
    "MAIL_POLL_AGENT_MAILBOX_OBJECT_ID": "mailbox-object-id",
    "MAIL_POLL_REPLY_TO": "intake@example.com",
}


class MailPollPlanTests(unittest.TestCase):
    @patch.dict(os.environ, ENV, clear=True)
    def test_workflow_is_disabled_and_uses_graph_managed_identity(self) -> None:
        definition = provision.workflow_definition("japaneast")
        self.assertEqual(definition["properties"]["state"], "Disabled")
        actions = definition["properties"]["definition"]["actions"]
        graph = actions["Get_graph_delta_page"]["inputs"]
        self.assertEqual(
            graph["authentication"]["audience"],
            "https://graph.microsoft.com",
        )
        self.assertEqual(
            graph["authentication"]["type"],
            "ManagedServiceIdentity",
        )
        self.assertEqual(
            actions["Get_poll_plan"]["inputs"]["body"]["type"],
            provision.POLL_TYPE,
        )
        self.assertEqual(
            actions["Process_graph_delta_page"]["inputs"]["body"]["type"],
            provision.GRAPH_PAGE_TYPE,
        )
        self.assertNotIn("ApiConnection", json.dumps(definition))

    @patch.dict(os.environ, ENV, clear=True)
    def test_workflow_decodes_both_host_response_shapes(self) -> None:
        definition = provision.workflow_definition("japaneast")
        actions = definition["properties"]["definition"]["actions"]
        self.assertIn("$content", actions["Decode_poll_plan"]["inputs"])
        self.assertIn(
            "$content",
            actions["Decode_processed_page"]["inputs"],
        )

    @patch.dict(os.environ, ENV, clear=True)
    def test_send_is_sequential_claimed_and_no_retry(self) -> None:
        definition = provision.workflow_definition("japaneast")
        loop = definition["properties"]["definition"]["actions"][
            "For_each_queued_mail"
        ]
        actions = loop["actions"]
        send = actions["Send_when_claimed"]["actions"][
            "Send_agent_graph_mail"
        ]
        self.assertEqual(
            loop["runtimeConfiguration"]["concurrency"]["repetitions"],
            1,
        )
        self.assertEqual(send["inputs"]["retryPolicy"]["type"], "none")
        self.assertIn("attachments", send["inputs"]["body"]["message"])
        self.assertEqual(
            set(provision.MAIL_INVOCATION_TYPES),
            {
                provision.POLL_TYPE,
                provision.GRAPH_PAGE_TYPE,
                provision.DELIVERY_TYPE,
            },
        )

    @patch.dict(os.environ, ENV, clear=True)
    def test_plan_hash_changes_when_enable_state_changes(self) -> None:
        disabled = provision.workflow_definition("japaneast")
        enabled = provision.workflow_definition(
            "japaneast",
            enabled=True,
        )
        self.assertNotEqual(
            provision.canonical_plan(disabled)[1],
            provision.canonical_plan(enabled)[1],
        )


if __name__ == "__main__":
    raise SystemExit(unittest.main())
