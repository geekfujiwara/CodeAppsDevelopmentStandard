"""Verify that Teams and conversation-asset routing follows the scoped SDK intent."""

import ast
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from overlay_fixtures import semantic_scope
from test_agent_identity import overlay
from identity_test_overlay import teammate_agent

TEMPLATE = (
    Path(__file__).resolve().parents[2]
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "teammate_agent.py"
)
WORK_IQ = TEMPLATE.with_name("work_iq_tools.py")
CALENDAR = TEMPLATE.with_name("calendar_availability.py")


class OutboundTeamsRequestTests(unittest.TestCase):
    def test_outreach_selection_uses_the_current_sdk_intent(self):
        message = "さっきの件、先方に一言お願い"
        self.assertFalse(teammate_agent.is_outbound_teams_request(message))
        with semantic_scope(overlay.__name__, message, teams_outreach=True):
            self.assertTrue(teammate_agent.is_outbound_teams_request(message))

    def test_custom_skills_require_owner_private_teams(self):
        tree = ast.parse(TEMPLATE.read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "is_owner_private_teams"
        )
        namespace = {"os": os, "Activity": object}
        exec(
            compile(
                ast.fix_missing_locations(
                    ast.Module(body=[function], type_ignores=[])
                ),
                str(TEMPLATE),
                "exec",
            ),
            namespace,
        )
        verify = namespace["is_owner_private_teams"]
        activity = SimpleNamespace(
            type="message",
            channel_id="msteams",
            conversation=SimpleNamespace(conversation_type="personal"),
            from_property=SimpleNamespace(aad_object_id="owner-id"),
        )
        with patch.dict(os.environ, {"TEAMMATE_OWNER_ID": "owner-id"}):
            self.assertTrue(verify(activity))
            activity.from_property.aad_object_id = "other-id"
            self.assertFalse(verify(activity))
            activity.from_property.aad_object_id = "owner-id"
            activity.conversation.conversation_type = "channel"
            self.assertFalse(verify(activity))
            activity.conversation.conversation_type = "personal"
            activity.channel_id = "agents:email"
            self.assertFalse(verify(activity))
            activity.channel_id = "msteams"
            activity.type = "event"
            self.assertFalse(verify(activity))

    def test_profile_tool_can_resolve_the_fresh_hired_user_from_activity(self):
        tree = ast.parse(TEMPLATE.read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "recipient_agent_user_id"
        )
        namespace = {"Activity": object}
        exec(
            compile(
                ast.fix_missing_locations(
                    ast.Module(body=[function], type_ignores=[])
                ),
                str(TEMPLATE),
                "exec",
            ),
            namespace,
        )
        resolve = namespace["recipient_agent_user_id"]
        self.assertEqual(
            resolve(SimpleNamespace(
                recipient=SimpleNamespace(
                    agentic_user_id="agent-id",
                    id="8:orgid:agent-id",
                )
            )),
            "agent-id",
        )
        recipient = SimpleNamespace(
            model_dump=lambda **_kwargs: {
                "agenticUserId": "agent-from-dump"
            },
            id="8:orgid:fallback-id",
        )
        self.assertEqual(
            resolve(SimpleNamespace(recipient=recipient)),
            "agent-from-dump",
        )

    def test_history_presentation_gate_requires_an_image_reference(self):
        message = "先ほどの画像を使って 3 枚の PowerPoint を作って image.pptx"
        with semantic_scope(overlay.__name__, message, history_presentation=True,
                            presentation_filename="image.pptx"):
            self.assertEqual(teammate_agent.history_presentation_filename(message), "image.pptx")
        message = "さっきのニュース2件を4枚のPowerPointにして news.pptx"
        with semantic_scope(overlay.__name__, message, presentation_filename="news.pptx"):
            self.assertIsNone(teammate_agent.history_presentation_filename(message))

    def test_acceptance_markers_do_not_require_a_machine_preface(self):
        source = ast.parse(WORK_IQ.read_text(encoding="utf-8"))
        values = {
            node.targets[0].id: ast.literal_eval(node.value.args[0])
            for node in source.body
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in {"_marker", "_people_marker"}
            and isinstance(node.value, ast.Call)
        }
        marker = "accept-" + "a" * 32 + "-workiq-people"
        self.assertIsNotNone(
            re.search(
                values["_people_marker"],
                f"MODという社員を探して。確認番号 {marker} を返して",
            )
        )
        calendar = ast.parse(CALENDAR.read_text(encoding="utf-8"))
        pattern = next(
            ast.literal_eval(node.value.args[0])
            for node in calendar.body
            if isinstance(node, ast.Assign)
            and getattr(node.targets[0], "id", "") == "_MARKER"
        )
        marker = (
            "accept-" + "b" * 32 + "-agent-calendar-availability"
        )
        self.assertIsNotNone(
            re.search(pattern, f"空き状況だけ教えて。確認番号 {marker}")
        )


if __name__ == "__main__":
    unittest.main()
