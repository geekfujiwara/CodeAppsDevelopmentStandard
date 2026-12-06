"""Guard the Teams-reach-out gate used by the Foundry Autopilot template.

The teammate only receives the Teams MCP server when the turn asks it to reach
someone else. The first version matched English words only, so a Japanese
"チャットで聞いて" silently dropped the tool and scheduling stalled: the agent
could propose times but never confirm them with the other person.
"""

import ast
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from unittest.mock import patch

TEMPLATE = (
    Path(__file__).resolve().parents[2]
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "teammate_agent.py"
)
WORK_IQ = TEMPLATE.with_name("work_iq_tools.py")
CALENDAR = TEMPLATE.with_name("calendar_availability.py")


def _constants() -> dict[str, str]:
    values: dict[str, str] = {}
    for node in ast.parse(TEMPLATE.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "").startswith("_TEAMS_"):
            values[node.targets[0].id] = ast.literal_eval(node.value)
    return values


def is_outbound(message: str) -> bool:
    values = _constants()
    action, target = values["_TEAMS_ACTION"], values["_TEAMS_TARGET"]
    return bool(
        re.search(rf"{action}.{{0,80}}{target}", message, re.IGNORECASE)
        or re.search(rf"{target}.{{0,80}}{action}", message, re.IGNORECASE)
    )


class OutboundTeamsRequestTests(unittest.TestCase):
    def test_japanese_requests_reach_the_teams_tool(self):
        for message in (
            "佐藤さんにチャットで空いているか聞いて",
            "打ち合わせの候補を出して、本人にチャットで確認してほしい",
            "チームのチャネルに投稿して",
            "山田さんに Teams で連絡して",
            "その内容をメッセージで伝えておいて",
        ):
            with self.subTest(message=message):
                self.assertTrue(is_outbound(message))

    def test_english_requests_still_match(self):
        for message in ("send a message to the team chat", "post this in the channel"):
            with self.subTest(message=message):
                self.assertTrue(is_outbound(message))

    def test_ordinary_turns_keep_the_tool_out(self):
        for message in ("今週の予定を教えて", "来週の空き時間を探して", "猫の絵を描いて"):
            with self.subTest(message=message):
                self.assertFalse(is_outbound(message))

    def test_template_calls_the_gate_instead_of_hardcoding_false(self):
        source = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("include_teams=include_teams", source)
        self.assertIn("is_outbound_teams_request(message)", source)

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
        tree = ast.parse(TEMPLATE.read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "history_presentation_filename"
        )
        namespace = {"re": re, "Optional": Optional}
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
        history_presentation = namespace["history_presentation_filename"]
        self.assertEqual(
            history_presentation(
                "先ほどの画像を使って 3 枚の PowerPoint を作って image.pptx"
            ),
            "image.pptx",
        )
        self.assertIsNone(
            history_presentation(
                "さっきのニュース2件を4枚のPowerPointにして news.pptx"
            )
        )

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
