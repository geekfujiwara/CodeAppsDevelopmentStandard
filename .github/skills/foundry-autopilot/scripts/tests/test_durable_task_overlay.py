import importlib
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx

OVERLAY = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scaffold_ai_teammate import render_tree
from overlay_fixtures import semantic_scope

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
directory = importlib.import_module(f"{PACKAGE.__name__}.work_iq_tools")

OWNER, OTHER = str(UUID(int=1)), str(UUID(int=2))
NOW = datetime(2026, 12, 14, 0, tzinfo=timezone.utc)


class DurableOverlayTests(unittest.IsolatedAsyncioTestCase):
    async def test_schedule_cancellation_matches_owner_titles_and_preserves_the_exception(self):
        book = schedules.ScheduleBook(schedules.MemoryRows())
        reference = {"conversation": {"id": "private-chat"}}

        async def register(owner_id, title):
            return await book.create(
                owner_id=owner_id, owner_name="Requester", title=title, instruction="Synthetic work",
                repeat="daily", at="10:00", zone_name="Asia/Tokyo", reference=reference, now=NOW,
            )

        kept = await register(OWNER, "Weekly report")
        cancelled = await register(OWNER, "Morning news")
        other = await register(OTHER, "Morning news")
        tools = schedules.build_schedule_tools(
            book=book, owner_id=OWNER, owner_name="Requester", zone_name="Asia/Tokyo", reference=reference,
        )
        delete = next(tool for tool in tools if tool.name == "delete_schedule")
        request = "Keep the weekly report and cancel the other schedules."
        interpret = AsyncMock(return_value={"authorized": True, "source_span": request})
        with semantic_scope(PACKAGE.__name__, request, interpreter=interpret):
            rejected = await delete.handler(SimpleNamespace(arguments={"keep_schedule_ids": [other["id"]]}))
            self.assertEqual(rejected.result_type, "failure")
            interpret.assert_not_awaited()
            self.assertEqual({row["id"] for row in await book.list_for(OWNER)}, {kept["id"], cancelled["id"]})
            result = await delete.handler(SimpleNamespace(arguments={"keep_schedule_ids": [kept["id"]]}))

        self.assertEqual(result.result_type, "success")
        arguments = interpret.await_args.args[1]["arguments"]
        self.assertEqual([row["title"] for row in arguments["keep"]], [kept["title"]])
        self.assertEqual([row["title"] for row in arguments["cancel"]], [cancelled["title"]])
        self.assertEqual(json.loads(result.text_result_for_llm)["verified_kept"], [kept["title"]])
        self.assertEqual(await book.list_for(OWNER), [kept])
        self.assertEqual(await book.list_for(OTHER), [other])

    async def test_running_tick_does_not_recreate_a_cancelled_schedule(self):
        class DeleteBeforeFinish(schedules.MemoryRows):
            async def put(self, key, value, etag=None):
                if value.get("last_result"):
                    await self.delete(key)
                await super().put(key, value, etag=etag)

        book = schedules.ScheduleBook(DeleteBeforeFinish())
        row = await book.create(
            owner_id=OWNER, owner_name="Requester", title="News", instruction="Summarize news",
            repeat="daily", at="10:00", zone_name="Asia/Tokyo",
            reference={"conversation": {"id": "chat"}}, now=NOW,
        )
        await book.finish(row, "handed_over")
        self.assertEqual(await book.list_for(OWNER), [])

    async def test_generated_roster_uses_agent_graph_for_unsupported_not_denied_work_iq(self):
        agent = str(UUID(int=3))
        activity = SimpleNamespace(type="message", channel_id="msteams", id="msg", text="list direct reports",
                                   from_property=SimpleNamespace(aad_object_id=OWNER),
                                   conversation=SimpleNamespace(id="chat"))
        manager = {"id": OWNER, "displayName": "Example Manager", "accountEnabled": True, "userType": "Member"}
        member = {**manager, "id": OTHER, "displayName": "Example Report"}
        work_iq = AsyncMock(side_effect=directory.WorkIQFailure("reports-workiq-unsupported", "unsupported"))
        graph = AsyncMock(side_effect=[[manager], [member]])
        token = AsyncMock(side_effect=lambda scope: "agent-graph" if scope == directory.GRAPH_SCOPE else "agent-workiq")
        with (
            patch.object(directory, "define_tool", side_effect=lambda name, **kwargs: kwargs["handler"]),
            patch.object(directory, "verify_private_agent_chat", new_callable=AsyncMock),
            patch.object(directory, "search_internal_people", work_iq),
            patch.object(directory, "graph_directory_pages", graph),
        ):
            handler, = directory.build_work_iq_tools(context=SimpleNamespace(activity=activity), owner=OWNER,
                                                      agent=agent, graph_token=token)
            params = directory.PeopleSearchParams(query=manager["displayName"], direct_reports=True)
            result = await handler(params, None)
            self.assertIn(member["displayName"], result)
            work_iq.assert_awaited_once_with("agent-workiq", agent, manager["displayName"], 25, direct_reports=True)
            self.assertEqual(graph.await_args.args[1], "agent-graph")
            self.assertTrue(graph.await_args.args[2].startswith(f"/users/{OWNER}/directReports?"))
            graph.reset_mock()
            work_iq.side_effect = directory.WorkIQFailure("reports-workiq-failed", "denied")
            self.assertEqual((await handler(params, None)).error, "reports-workiq-failed")
            graph.assert_not_awaited()

    async def test_generated_roster_rejects_untrusted_next_page(self):
        def respond(request):
            return httpx.Response(200, json={"value": [], "@odata.nextLink": "https://other.example/next"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with self.assertRaisesRegex(directory.WorkIQFailure, "safe, complete page"):
                await directory.graph_directory_pages(client, "agent-graph", f"/users/{OWNER}/directReports")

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
