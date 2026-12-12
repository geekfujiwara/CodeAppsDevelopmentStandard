import importlib
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import httpx

OVERLAY = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scaffold_ai_teammate import render_tree

OUTPUT = tempfile.TemporaryDirectory()
unittest.addModuleCleanup(OUTPUT.cleanup)
GENERATED = Path(OUTPUT.name) / "generated"
if unresolved := render_tree(OVERLAY, GENERATED, {"AGENT_DISPLAY_NAME": "Sample"}):
    raise AssertionError(f"Unresolved generated runtime variables: {sorted(unresolved)}")
for generated in GENERATED.rglob("*.py"):
    compile(generated.read_text(encoding="utf-8"), str(generated), "exec")
PACKAGE = types.ModuleType("durable_overlay_under_test")
PACKAGE.__path__ = [str(GENERATED)]
sys.modules[PACKAGE.__name__] = PACKAGE
tasks = importlib.import_module(f"{PACKAGE.__name__}.durable_tasks")
schedules = importlib.import_module(f"{PACKAGE.__name__}.schedules")
recovery = importlib.import_module(f"{PACKAGE.__name__}.task_recovery")

OWNER, OTHER = str(UUID(int=1)), str(UUID(int=2))
NOW = datetime(2026, 12, 14, 0, tzinfo=timezone.utc)


class DurableOverlayTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovery_reads_later_pages_with_equivalent_graph_encoding(self):
        agent, tenant = str(UUID(int=3)), str(UUID(int=4))
        params = recovery.RestoreRequest(
            chat_id="19:source@thread.v2", message_id="source", goal="Review the plan",
            source_excerpt="Please review this plan",
        )
        source = {"id": "source", "messageType": "message", "createdDateTime": NOW.isoformat(),
                  "from": {"user": {"id": OWNER}}, "body": {"content": params.source_excerpt}}
        pages = [
            {"value": [{"id": "later"}], "@odata.nextLink":
             "https://graph.microsoft.com/v1.0/chats/19:source@thread.v2/messages?$skiptoken=next"},
            {"value": [source], "@odata.nextLink":
             "https://graph.microsoft.com/v1.0/chats/19:source@thread.v2/messages?$skiptoken=older"},
        ]

        def respond(request):
            if request.url.path.endswith("/messages/source"):
                return httpx.Response(200, json=source)
            if request.url.path.endswith("/me"):
                return httpx.Response(200, json={"id": agent})
            if request.url.path.endswith("/members"):
                return httpx.Response(200, json={"value": [
                    {"userId": OWNER, "email": "requester@example.com", "tenantId": tenant, "roles": ["owner"]},
                    {"userId": agent},
                ]})
            if request.url.path.endswith("/messages"):
                return httpx.Response(200, json=pages.pop(0))
            return httpx.Response(200, json={"chatType": "oneOnOne", "id": params.chat_id})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            requester, history = await recovery.verified_source(
                http, "agent-token", params, agent=agent, tenant=tenant, domains={"example.com"}, now=NOW,
            )
        self.assertEqual(requester.id, OWNER)
        self.assertEqual([row["id"] for row in history], ["later", "source"])
        self.assertEqual(pages, [])

    async def test_persistence_owner_isolation_and_once_only_ack(self):
        rows = schedules.MemoryRows()
        book = tasks.TaskLedger(rows)
        task = await book.accept(
            owner_id=OWNER, owner_name="Requester", source_id="message", goal="Review the plan",
            reference={"user": {"aadObjectId": OWNER}, "conversation": {
                "id": "chat", "conversationType": "personal",
            }}, zone="Asia/Tokyo", now=NOW,
        )
        restarted = tasks.TaskLedger(rows)
        self.assertEqual(len(await restarted.list_for(OWNER)), 1)
        self.assertEqual(await restarted.list_for(OTHER), [])
        self.assertTrue(await restarted.reserve_ack(OWNER, task["id"]))
        self.assertFalse(await restarted.reserve_ack(OWNER, task["id"]))
        with self.assertRaises(ValueError):
            await restarted.update(OTHER, task["id"], status="completed", progress="", waiting_for="")
        self.assertEqual(await restarted.claim_due(NOW + timedelta(minutes=59)), [])
        self.assertEqual(len(await restarted.claim_due(NOW + timedelta(hours=1))), 1)
        self.assertEqual(await restarted.claim_due(NOW + timedelta(hours=2)), [])

    def test_friday_close_and_weekend_roll_to_monday(self):
        friday_close = datetime(2026, 12, 11, 9, tzinfo=timezone.utc)
        self.assertEqual(tasks.business_due(friday_close, "Asia/Tokyo"), NOW.isoformat())
        self.assertEqual(tasks.business_due(friday_close + timedelta(days=1), "Asia/Tokyo"), NOW.isoformat())
