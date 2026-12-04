"""Owner-created Custom Skills stay indexed, bounded, and next-turn activatable."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "custom_skills.py"
)


class BaseModel:
    def __init__(self, **values):
        self.__dict__.update(values)


def field(**_kwargs):
    return None


copilot = types.ModuleType("copilot")
copilot.Tool = object
copilot.define_tool = lambda *args, **kwargs: (args, kwargs)
copilot_tools = types.ModuleType("copilot.tools")


class ToolResult:
    def __init__(self, **values):
        self.__dict__.update(values)


copilot_tools.ToolResult = ToolResult
sys.modules.setdefault("copilot", copilot)
sys.modules.setdefault("copilot.tools", copilot_tools)

pydantic = types.ModuleType("pydantic")
pydantic.BaseModel = BaseModel
pydantic.Field = field
sys.modules.setdefault("pydantic", pydantic)


class AzureError(Exception):
    pass


azure_core = types.ModuleType("azure.core")
azure_core_exceptions = types.ModuleType("azure.core.exceptions")
azure_core_exceptions.AzureError = AzureError
sys.modules.setdefault("azure", types.ModuleType("azure"))
sys.modules.setdefault("azure.core", azure_core)
sys.modules.setdefault("azure.core.exceptions", azure_core_exceptions)

httpx = types.ModuleType("httpx")


class HttpError(Exception):
    pass


httpx.HTTPError = HttpError
sys.modules.setdefault("httpx", httpx)

package = types.ModuleType("custom_skill_tests")
package.__path__ = []
sys.modules["custom_skill_tests"] = package
dataverse = types.ModuleType("custom_skill_tests.dataverse")
dataverse.Dataverse = object
dataverse.eval_agent_key = lambda: "agent-key"
dataverse.odata_literal = lambda value: value.replace("'", "''")
sys.modules[dataverse.__name__] = dataverse

SPEC = importlib.util.spec_from_file_location(
    "custom_skill_tests.custom_skills", SCRIPT
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class FakeDataverse:
    def __init__(self):
        self.rows: list[dict] = []
        self.gets = 0
        self.enabled = True
        self.created = 0

    async def get(self, query: str) -> dict:
        self.gets += 1
        if "(" in query:
            return self.rows[0]
        return {"value": self.rows}

    async def post_created(self, _entity_set: str, record: dict) -> str:
        self.created += 1
        row_id = "00000000-0000-0000-0000-000000000001"
        self.rows.append({"pfx_skillid": row_id, **record})
        return row_id

    async def delete(self, _entity_set: str, row_id: str, **_kwargs) -> None:
        self.rows = [
            row for row in self.rows if row.get("pfx_skillid") != row_id
        ]

    async def close(self) -> None:
        return None


class CustomSkillTests(unittest.IsolatedAsyncioTestCase):
    def test_conversation_skill_creation_uses_the_persistent_route(self):
        for message in (
            "この内容でスキルを作って",
            "再利用できる定型手順として保存して",
            "新しいスキルを登録してください",
        ):
            with self.subTest(message=message):
                self.assertTrue(MODULE.is_create_request(message))
        self.assertFalse(MODULE.is_create_request("このスキルの意味を説明して"))

    def params(self, **overrides):
        values = {
            "name": "weekly-summary",
            "title": "Weekly summary",
            "summary": "Create a concise weekly status summary.",
            "triggers": ["週次まとめを作る", "weekly status"],
            "instructions": "Reply with the supplied canary and then summarize the current task.",
        }
        values.update(overrides)
        return MODULE.CustomSkillParams(**values)

    async def test_create_reads_back_and_next_turn_loads_only_the_matching_body(self):
        fake = FakeDataverse()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake

        created = await store.create(self.params())
        self.assertFalse(created["reused"])
        self.assertEqual(fake.created, 1)

        text, names = await store.activate_requested("週次まとめを作る")
        self.assertEqual(names, ["weekly-summary"])
        self.assertIn("Reply with the supplied canary", text)
        self.assertEqual(
            MODULE.indexed_triggers(fake.rows[0]["pfx_summary"]),
            ["週次まとめを作る", "weekly status"],
        )

        before = fake.gets
        _, _ = await store.activate_requested("weekly status")
        self.assertEqual(fake.gets, before + 1)

    async def test_exact_duplicate_is_reused_and_name_collision_is_rejected(self):
        fake = FakeDataverse()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        await store.create(self.params())
        repeated = await store.create(self.params())
        self.assertTrue(repeated["reused"])
        with self.assertRaisesRegex(ValueError, "different Custom Skill"):
            await store.create(self.params(title="Different"))

    async def test_invalid_triggers_and_oversized_index_are_rejected(self):
        for triggers in (["x"], ["same", "same"], ["line\nbreak"]):
            with self.subTest(triggers=triggers):
                with self.assertRaises(ValueError):
                    MODULE.skill_body(self.params(triggers=triggers))
        class FullStore(FakeDataverse):
            async def get(self, query: str) -> dict:
                self.gets += 1
                if "skillkey eq" in query:
                    return {"value": []}
                return {"value": [
                    {"pfx_skillid": f"id-{index}"}
                    for index in range(MODULE.SKILL_MAX)
                ]}

        fake = FullStore()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        with self.assertRaisesRegex(ValueError, "50 Custom Skills"):
            await store.create(self.params())

    async def test_read_back_mismatch_rolls_back_the_row(self):
        class BadReadBack(FakeDataverse):
            async def get(self, query: str) -> dict:
                self.gets += 1
                if "(" in query:
                    row = dict(self.rows[0])
                    row["pfx_body"] = "tampered"
                    return row
                if "skillkey eq" in query:
                    return {"value": []}
                return {"value": self.rows}

        fake = BadReadBack()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        with self.assertRaisesRegex(ValueError, "did not read back exactly"):
            await store.create(self.params())
        self.assertEqual(fake.rows, [])


if __name__ == "__main__":
    unittest.main()
