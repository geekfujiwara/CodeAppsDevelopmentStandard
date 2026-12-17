import hashlib
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("feature_acceptance", SCRIPTS / "test_first_stage.py")
acceptance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acceptance)
with patch.dict(sys.modules, {"test_first_stage": acceptance}):
    import verify_feature_improvement_live as verifier
from test_natural_teammate_e2e import harness_evidence_complete

DIGEST = "sha256:" + "a" * 64
MESSAGE_ID = "1234567890"
NOW = "2026-01-02T03:04:05Z"
TOOL = "create_office_document"


class FeatureVerificationTests(unittest.TestCase):
    def setUp(self):
        self.message = {"id": MESSAGE_ID, "createdDateTime": NOW, "from": {"user": {"id": "owner"}},
                        "body": {"content": "Please make a Word document."}}
        self.turn = {"test_query": self.message["body"]["content"], "test_runtimeversion": "2",
                     "test_toolcalls": [{"name": TOOL, "success": True}], "test_response": "Document ready."}
        reply = {"from": {"user": {"id": "agent"}}, "createdDateTime": "2026-01-02T03:05:00Z",
                 "body": {"content": "<p>Document ready.</p>"}}
        self.acc = SimpleNamespace(
            env={"AGENT_OWNER_ID": "owner"}, graph=object(), key="teammate", chat="owner-chat", agent="agent",
            prefix="test", poll=0, timeout=1, request=Mock(return_value=self.message),
            hub=Mock(return_value=[self.turn]), collection=Mock(return_value=[reply]),
        )
        self.args = SimpleNamespace(
            message_id=MESSAGE_ID, runtime_version="2", image_digest=DIGEST,
            require_tool=[TOOL], require_bound_tool=[TOOL], exactly_once=[TOOL],
            reply_contains=["Document ready"], trace_evidence=["Saved bytes verified"],
        )

    def test_scoped_readback_correlates_historical_activity_and_outcome(self):
        with patch.object(verifier, "verify_harness_runtime") as harness:
            result = verifier.verify_turn(self.acc, self.args)
        self.assertEqual(result["status"], "turn-verified")
        _, expression = self.acc.hub.call_args.args
        self.assertIn(hashlib.sha256(b"owner-chat").hexdigest()[:40], expression)
        self.assertIn("test_occurredon ge 2026-01-02T03:04:00Z", expression)
        self.assertIn("test_occurredon le 2026-01-02T03:19:05Z", expression)
        self.assertEqual(self.acc.request.call_args.args[1], "GET")
        self.assertEqual(harness.call_args.kwargs["bound_tools"], (TOOL,))
        self.assertEqual(harness.call_args.kwargs["expected_messages"], ("Saved bytes verified",))
        self.assertEqual(harness.call_args.kwargs["exactly_once"], (TOOL,))
        self.assertNotIn(self.message["body"]["content"], str(result))

    def test_duplicate_hub_match_or_wrong_runtime_stops_before_reply(self):
        self.acc.hub.return_value = [self.turn, self.turn.copy()]
        with self.assertRaisesRegex(ValueError, "Multiple Hub turns"):
            verifier.verify_turn(self.acc, self.args)
        self.acc.hub.return_value = [{**self.turn, "test_runtimeversion": "1"}]
        with self.assertRaisesRegex(ValueError, "different container"):
            verifier.verify_turn(self.acc, self.args)
        self.acc.collection.assert_not_called()

    def test_existing_only_never_creates_a_chat(self):
        acc = object.__new__(acceptance.Acceptance)
        acc.env = {"AGENT_OWNER_ID": "owner", "AGENT_INSTANCE_APP_ID": "app"}
        acc.agent, acc.key, acc.prefix = "agent", "teammate", "test"
        acc.graph = acc.directory = object()
        acc.request = Mock(side_effect=[{"id": "owner"}, {"identityParentId": "app"}])
        acc.hub = Mock(return_value=[{"test_name": "Teammate"}])
        acc.collection = Mock(return_value=[])
        with self.assertRaisesRegex(ValueError, "No chat was created"):
            acc.connect(require_skills=False, existing_only=True)
        self.assertEqual([call.args[1] for call in acc.request.call_args_list], ["GET", "GET"])

    def test_failed_attempt_cannot_hide_behind_one_success(self):
        first, second = "a" * 64, "b" * 64
        messages = [
            "Copilot SDK turn started: turn", "Copilot SDK turn completed: turn",
            f"Copilot SDK tool: {TOOL} call={first}",
            f"Copilot Harness tool registered: {TOOL} call={first}",
            f"Copilot Harness tool authorized: {TOOL} call={first}",
            f"Copilot SDK tool completed: {TOOL} success=True call={first}",
        ]
        self.assertTrue(harness_evidence_complete(messages, [TOOL], bound_tools=(TOOL,), exactly_once=(TOOL,)))
        messages.extend([f"Copilot SDK tool: {TOOL} call={second}",
                         f"Copilot SDK tool completed: {TOOL} success=False call={second}"])
        self.assertFalse(harness_evidence_complete(messages, [TOOL], bound_tools=(TOOL,), exactly_once=(TOOL,)))
