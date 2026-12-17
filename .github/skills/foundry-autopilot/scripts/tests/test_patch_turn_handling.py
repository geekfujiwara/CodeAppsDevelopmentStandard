"""The quickstart host is patched, not forked: check the patch still lands on the upstream shape."""

import sys
import tempfile
import unittest
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scaffold_ai_teammate as scaffold  # noqa: E402

UPSTREAM = '''from .agent_interface import AgentInterface, check_agent_inheritance
from .email_channel_compat import (
    is_email_activity,
)


class Host:
    def _setup_handlers(self) -> None:
        async def on_message(context, _):
            try:
                user_message = context.activity.text or ""
                if not user_message.strip() or user_message.strip() == "/help":
                    return

                logger.info("%s", user_message)
                await context.send_activity(_create_message_activity(response))
            except Exception as ex:
                logger.exception("Error processing message")
                if is_email_activity(context.activity):
                    return
                session_id = os.getenv("FOUNDRY_AGENT_SESSION_ID") or "(not set)"
                await context.send_activity(
                    "Sorry, something went wrong while processing your message.\\n"
                    f"FOUNDRY_AGENT_SESSION_ID: {session_id}\\n"
                    f"Exception: {ex}"
                )
'''


class PatchTurnHandlingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "host_agent_server.py"
        self.path.write_text(UPSTREAM, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_patch_lands_and_compiles(self):
        self.assertTrue(scaffold.patch_turn_handling(self.path))
        patched = self.path.read_text(encoding="utf-8")
        compile(patched, str(self.path), "exec")
        self.assertIn("if not has_files(context.activity):", patched)
        self.assertIn("from .incoming_files import has_files", patched)
        self.assertNotIn("Exception: {ex}", patched)

    def test_rerun_is_a_no_op(self):
        scaffold.patch_turn_handling(self.path)
        once = self.path.read_text(encoding="utf-8")
        self.assertTrue(scaffold.patch_turn_handling(self.path))
        self.assertEqual(once, self.path.read_text(encoding="utf-8"))

    def test_graph_delivery_avoids_empty_reply_and_private_body_logging(self):
        self.assertTrue(scaffold.patch_turn_handling(self.path))
        patched = self.path.read_text(encoding="utf-8")
        self.assertIn("if not requested_modes(user_message):", patched)
        self.assertIn("if response or not requested_modes(user_message):", patched)
        self.assertIn('logger.error("Error processing private work visualization")', patched)

    def test_changed_upstream_is_reported(self):
        self.path.write_text("class Host: pass\n", encoding="utf-8")
        self.assertFalse(scaffold.patch_turn_handling(self.path))

    def test_daily_report_body_does_not_reach_generated_host_logs(self):
        self.assertTrue(scaffold.patch_turn_handling(self.path))
        patched = self.path.read_text(encoding="utf-8")
        self.assertIn('if not is_private_team_handoff(user_message) and not is_private_team_activity(context.activity):', patched)
        self.assertIn('if is_private_team_handoff(context.activity.text or "") or is_private_team_activity(context.activity):', patched)

    def test_group_mention_patch_is_required_and_idempotent(self):
        source = '''from .agent_interface import AgentInterface, check_agent_inheritance
class Host:
    def _setup_handlers(self):
        async def help_handler(context: TurnContext, _: TurnState) -> None:
            await context.send_activity("hello")
        async def on_message(context: TurnContext, _: TurnState) -> None:
            await self.agent_instance.process_user_message(context.activity.text)
        async def on_installation_update(context: TurnContext, _: TurnState) -> None:
            if action == "add":
                await help_handler(context, _)
'''
        self.path.write_text(source, encoding="utf-8")
        self.assertTrue(scaffold.patch_mention_gate(self.path))
        patched = self.path.read_text(encoding="utf-8")
        compile(patched, str(self.path), "exec")
        self.assertEqual(patched.count("if not should_handle_teams_message(context.activity):"), 2)
        self.assertIn('if action == "add" and not should_handle_teams_message(context.activity):', patched)
        self.assertTrue(scaffold.patch_mention_gate(self.path))
        self.assertEqual(patched, self.path.read_text(encoding="utf-8"))
        self.path.write_text(source.replace('            if action == "add":', '            if action == "install":'),
                             encoding="utf-8")
        self.assertFalse(scaffold.patch_mention_gate(self.path))

    def test_group_gate_uses_structured_mention_identity(self):
        template = (Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot"
                    / "__PKG__" / "teams_mention_gate.py")
        gate = run_path(str(template))["should_handle_teams_message"]
        recipient = SimpleNamespace(id="agent", aad_object_id=None, agentic_app_id=None, agentic_user_id=None)
        for kind in ("groupChat", "channel", ""):
            activity = SimpleNamespace(channel_id="msteams", conversation=SimpleNamespace(
                conversation_type=kind, is_group=False), recipient=recipient, entities=[], text="@Mol")
            self.assertFalse(gate(activity))
            activity.entities = [{"type": "mention", "mentioned": {"id": "other"}}]
            self.assertFalse(gate(activity))
            activity.entities = [{"type": "mention", "mentioned": {"id": "agent"}}]
            self.assertTrue(gate(activity))
        activity.conversation.conversation_type = "personal"
        activity.entities = []
        self.assertTrue(gate(activity))


if __name__ == "__main__":
    unittest.main()
