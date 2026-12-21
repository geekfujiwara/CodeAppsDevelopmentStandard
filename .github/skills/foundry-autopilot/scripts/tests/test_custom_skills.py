"""Owner-created Custom Skills stay indexed, bounded, and next-turn activatable."""

from __future__ import annotations

import importlib.util
import hashlib
import json
from importlib import import_module
import unittest
from unittest.mock import patch

from overlay_fixtures import semantic_scope
from test_attachment_and_colleague_overlay import _load_overlay_package

PKG = _load_overlay_package()
MODULE = import_module(f"{PKG}.custom_skills")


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
        self.rows.append({"pfx_skillid": row_id, "@odata.etag": 'W/"1"', **record})
        return row_id

    async def try_patch(self, _entity_set: str, row_id: str, record: dict, *, etag: str) -> bool:
        row = next(row for row in self.rows if row["pfx_skillid"] == row_id)
        if row.get("@odata.etag") != etag:
            return False
        row.update(record)
        row["@odata.etag"] = 'W/"2"'
        return True

    async def delete(self, _entity_set: str, row_id: str, **_kwargs) -> None:
        self.rows = [
            row for row in self.rows if row.get("pfx_skillid") != row_id
        ]

    async def close(self) -> None:
        return None


class CustomSkillTests(unittest.IsolatedAsyncioTestCase):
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

        message = "週次のまとめをお願い"
        with semantic_scope(PKG, message, custom_skills=["weekly-summary"]):
            text, names = await store.activate_requested(message)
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

    async def test_update_preserves_frontmatter_and_reloads_new_body(self):
        fake = FakeDataverse()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        await store.create(self.params())
        before = fake.rows[0]["pfx_body"]
        params = MODULE.UpdateCustomSkillParams(
            name="weekly-summary", expected_sha256=hashlib.sha256(before.encode()).hexdigest(),
            old_text="summarize the current task", new_text="summarize the completed work",
        )
        result = await store.update(params)
        self.assertEqual(result["name"], "weekly-summary")
        self.assertEqual(fake.rows[0]["pfx_body"], before.replace(params.old_text, params.new_text))
        text, names = await store.activate_requested("weekly status")
        self.assertEqual(names, ["weekly-summary"])
        self.assertIn("summarize the completed work", text)

    async def test_update_rejects_stale_ambiguous_and_frontmatter_edits(self):
        fake = FakeDataverse()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        await store.create(self.params())
        body = fake.rows[0]["pfx_body"]
        base = dict(name="weekly-summary", expected_sha256=hashlib.sha256(body.encode()).hexdigest(),
                    old_text="summarize the current task", new_text="summarize completed work")
        for overrides in (
            {"expected_sha256": "0" * 64},
            {"old_text": 'name: "weekly-summary"'},
            {"old_text": "not present"},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                await store.update(MODULE.UpdateCustomSkillParams(**(base | overrides)))
            self.assertEqual(fake.rows[0]["pfx_body"], body)
        fake.rows.append(dict(fake.rows[0]))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            await store.update(MODULE.UpdateCustomSkillParams(**base))
        self.assertEqual(fake.rows[0]["pfx_body"], body)

    async def test_update_rejects_concurrent_changes(self):
        class ConflictStore(FakeDataverse):
            async def try_patch(self, *args, **kwargs):
                return False

        fake = ConflictStore()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        await store.create(self.params())
        body = fake.rows[0]["pfx_body"]
        with self.assertRaisesRegex(ValueError, "concurrently"):
            await store.update(MODULE.UpdateCustomSkillParams(
                name="weekly-summary", expected_sha256=hashlib.sha256(body.encode()).hexdigest(),
                old_text="summarize the current task", new_text="summarize completed work",
            ))
        self.assertEqual(fake.rows[0]["pfx_body"], body)

    async def test_read_and_update_tool_round_trip(self):
        fake = FakeDataverse()
        store = MODULE.CustomSkillStore(prefix="pfx", agent_key="agent-key")
        store._dataverse = fake
        await store.create(self.params())
        with patch.object(MODULE, "define_tool", side_effect=lambda _name, **kwargs: kwargs):
            reader = MODULE.build_custom_skill_read_tool(store=store)["handler"]
            updater = MODULE.build_custom_skill_update_tool(store=store)["handler"]
        read = json.loads(await reader(MODULE.SkillName(name="weekly-summary"), None))
        self.assertEqual(read["sha256"], hashlib.sha256(read["body"].encode()).hexdigest())
        result = await updater(MODULE.UpdateCustomSkillParams(
            name=read["name"], expected_sha256=read["sha256"],
            old_text="summarize the current task", new_text="summarize completed work",
        ), None)
        self.assertEqual(json.loads(result)["name"], "weekly-summary")
        self.assertIn("summarize completed work", (await reader(
            MODULE.SkillName(name="weekly-summary"), None
        )))


if __name__ == "__main__":
    unittest.main()
