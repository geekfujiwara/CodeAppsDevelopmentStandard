"""eval_turns.py: the row the hub reads for Foundry-hosted teammates."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

PKG_DIR = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
_CANDIDATE_RUNTIME = Path(__file__).resolve().parents[5] / "src" / "hello_world_a365_agent"
RUNTIME_DIR = _CANDIDATE_RUNTIME if _CANDIDATE_RUNTIME.is_dir() else PKG_DIR


class FakeDataverse:
    enabled = True

    def __init__(self) -> None:
        self.posts: list[tuple[str, dict]] = []

    async def post(self, entity_set: str, record: dict) -> None:
        self.posts.append((entity_set, record))

    async def close(self) -> None:
        return None


def load(package_dir: Path = PKG_DIR):
    package = types.ModuleType("et_pkg")
    package.__path__ = [str(package_dir)]
    dataverse = types.ModuleType("et_pkg.dataverse")
    dataverse.Dataverse = FakeDataverse
    dataverse.eval_agent_key = lambda: os.getenv("EVAL_AGENT_KEY", "")
    usage = types.ModuleType("et_pkg.usage")
    usage.cost_usd = lambda values: 0.00123
    sys.modules["et_pkg"] = package
    sys.modules["et_pkg.dataverse"] = dataverse
    sys.modules["et_pkg.usage"] = usage
    spec = importlib.util.spec_from_file_location("et_pkg.eval_turns", package_dir / "eval_turns.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TurnMirrorTests(unittest.TestCase):
    def test_a_turn_becomes_one_hub_row_under_this_teammate(self) -> None:
        module = load()
        with patch.dict(os.environ, {"PUBLISHER_PREFIX": "p", "EVAL_AGENT_KEY": "kai"}):
            mirror = module.TurnMirror()
            asyncio.run(mirror.record(
                query="q", response="a", tool_calls=["foundry_toolbox-web_search", "react_to_message"],
                actor="User", source="chat", occurred_on=datetime(2026, 9, 26, 1, 2, 3, tzinfo=timezone.utc),
            ))

        entity_set, row = mirror._dataverse.posts[0]
        self.assertEqual(entity_set, "p_evalturns")
        self.assertEqual(row["p_agentkey"], "kai")
        self.assertEqual(row["p_name"], "turn-2026-09-26T01:02:03+00:00")
        self.assertEqual(row["p_toolcount"], 2)
        self.assertEqual(json.loads(row["p_toolcalls"])[0], {"name": "web_search", "server": "foundry_toolbox"})
        self.assertIn("p_conversationkey", row)
        self.assertEqual(row["p_analysisstatus"], 1)

    def test_tool_events_are_written_with_redacted_observation_fields(self) -> None:
        module = load()
        with patch.dict(os.environ, {"PUBLISHER_PREFIX": "p", "EVAL_AGENT_KEY": "kai"}):
            mirror = module.TurnMirror()
            asyncio.run(mirror.record(
                query="q",
                response="a",
                tool_calls=["mcp-lookup"],
                tool_success=[True],
                tool_events=[{
                    "tool_call_id": "call-1",
                    "name": "lookup",
                    "server": "mcp",
                    "success": True,
                    "started_on": "2026-12-08T00:00:00+00:00",
                    "completed_on": "2026-12-08T00:00:01+00:00",
                    "duration_ms": 1000,
                    "argument_hash": "abc",
                    "argument_preview": '{"query":"safe"}',
                    "attempt": 1,
                }],
                actor="User",
                source="chat",
                conversation_id="private-conversation-id",
                session_id="session-1",
                operation_id="operation-1",
                usage={"input_tokens": 10, "output_tokens": 5},
            ))

        self.assertEqual(len(mirror._dataverse.posts), 2)
        _, event = mirror._dataverse.posts[1]
        self.assertEqual(event["p_status"], 2)
        self.assertEqual(event["p_toolcallid"], "call-1")
        self.assertEqual(event["p_argumentpreview"], '{"query":"safe"}')
        turn = mirror._dataverse.posts[0][1]
        self.assertNotEqual(turn["p_conversationid"], "private-conversation-id")
        self.assertEqual(turn["p_sessionid"], "session-1")
        self.assertEqual(turn["p_operationid"], "operation-1")
        self.assertEqual(turn["p_inputtokens"], 10)
        self.assertEqual(turn["p_costusd"], 0.00123)

    def test_sources_match_the_hub_labels(self) -> None:
        module = load()
        self.assertEqual(module.source_of(types.SimpleNamespace(type="event", channel_id="msteams")), "schedule")
        self.assertEqual(module.source_of(types.SimpleNamespace(type="message", channel_id="agents:email")), "mailbox")
        self.assertEqual(module.source_of(types.SimpleNamespace(type="message", channel_id="msteams")), "chat")

    def test_acceptance_marker_uses_the_current_turn_after_history_recall(self) -> None:
        message = (
            "テスト識別子: accept-11111111111111111111111111111111-workiq-calendar\n"
            "過去の会話\n"
            "テスト識別子: accept-22222222222222222222222222222222-meeting-create"
        )
        for package_dir in (PKG_DIR, RUNTIME_DIR):
            with self.subTest(package_dir=package_dir):
                self.assertEqual(
                    load(package_dir).acceptance_marker(message),
                    "accept-22222222222222222222222222222222-meeting-create",
                )

    def test_incomplete_and_failed_tools_are_distinguished_from_success(self) -> None:
        module = load()
        calls = json.loads(module.tool_calls_json(
            ["mcp_Calendar-find", "mcp_Calendar-find", "generate_image"], [False, True, None]
        ))
        self.assertEqual(calls, [
            {"server": "mcp_Calendar", "name": "find", "success": False},
            {"server": "mcp_Calendar", "name": "find", "success": True},
            {"name": "generate_image", "success": None},
        ])

    def test_nothing_is_written_without_an_agent_key(self) -> None:
        module = load()
        with patch.dict(os.environ, {"PUBLISHER_PREFIX": "p", "EVAL_AGENT_KEY": ""}):
            self.assertFalse(module.TurnMirror().enabled)


if __name__ == "__main__":
    unittest.main()
