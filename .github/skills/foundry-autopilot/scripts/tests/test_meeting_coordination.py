import asyncio
import copy
import importlib
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx

ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "templates" / "foundry-autopilot" / "__PKG__"
LOCAL = ROOT.parents[2] / "src" / "hello_world_a365_agent"
PACKAGE = types.ModuleType("meeting_overlay_under_test")
PACKAGE.__path__ = [str(LOCAL if (LOCAL / "meeting_coordinator.py").exists() else OVERLAY)]
sys.modules[PACKAGE.__name__] = PACKAGE
meeting = importlib.import_module(f"{PACKAGE.__name__}.meeting_coordinator")
graph_module = importlib.import_module(f"{PACKAGE.__name__}.meeting_graph")
state_module = importlib.import_module(f"{PACKAGE.__name__}.meeting_state")

NOW = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
AGENT, OWNER, PARTICIPANT, TENANT = (str(UUID(int=n)) for n in range(1, 5))
CHAT = "requester-chat"
TARGET = "participant-chat"
MAILS = ["owner@example.com", "person@example.com"]


class CompareAndSet:
    def __init__(self):
        self.data = {state_module.HEARTBEAT: ({"seen": NOW.isoformat()}, "1")}

    async def read(self, key):
        return copy.deepcopy(self.data.get(key))

    async def save(self, key, row, etag):
        current = self.data.get(key, (None, None))[1]
        if etag != current:
            return False
        self.data[key] = (copy.deepcopy(row), str(int(current or "0") + 1))
        return True


class MeetingStateBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_untrusted_or_expired_state_write_is_rejected_without_storage_access(self):
        state = state_module.MeetingState(None, bytes(range(32)))
        self.addAsyncCleanup(state.close)
        bucket = state_module.bucket_key(OWNER, CHAT)
        now = int(NOW.timestamp())
        payload = {"bucket": bucket, "op": "save", "stamp": now, "value": {"stage": "waiting"}}
        proof = state_module.signature(state.key, payload)

        with patch.object(state_module.time, "time", return_value=now), \
                patch.object(state.rows, "create", new_callable=AsyncMock) as create:
            tampered = {**payload, "value": {"stage": "booking"}}
            self.assertEqual((await state.serve({"payload": tampered, "proof": proof}))[1], 403)
            stale = {**payload, "stamp": now - 121}
            stale_proof = state_module.signature(state.key, stale)
            self.assertEqual((await state.serve({"payload": stale, "proof": stale_proof}))[1], 403)
            create.assert_not_awaited()
            self.assertEqual(await state.serve({"payload": payload, "proof": proof}), ({"saved": True}, 200))
            create.assert_awaited_once_with(bucket, {"stage": "waiting"})


class MeetingTimerTests(unittest.TestCase):
    def test_preflight_validates_the_live_timer_not_only_the_requested_setting(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "scripts"))
        from provision_schedule_trigger import meeting_timer_errors, workflow_body

        with patch.dict(os.environ, {"FOUNDRY_PROJECT_ENDPOINT": "https://example.com/api/projects/test"}):
            timer = workflow_body("eastus", 1, "test-agent")
            timer["properties"]["definition"]["triggers"]["Every_tick"]["recurrence"]["timeZone"] = "UTC"
            self.assertEqual(meeting_timer_errors(timer, "test-agent"), [])
            self.assertTrue(meeting_timer_errors(timer, "another-agent"))
            self.assertTrue(meeting_timer_errors(workflow_body("eastus", 15, "test-agent"), "test-agent"))


def activity(text, message_id):
    class Reference:
        def model_dump(self, **kwargs):
            return {"conversation": {"id": CHAT}}

    return types.SimpleNamespace(text=text, id=message_id, conversation=types.SimpleNamespace(id=CHAT),
                                 get_conversation_reference=Reference)


class MeetingFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = NOW
        self.addCleanup(patch.stopall)
        patch.object(meeting, "iso_now", lambda: self.clock).start()
        patch.dict("os.environ", {"ORGANIZATION_INTERNAL_DOMAINS": "example.com",
                                  "FOUNDRY_AGENT_VERSION": "test-version"}).start()
        self.state = CompareAndSet()
        self.mirror = types.SimpleNamespace(record=AsyncMock())
        self.meeting = meeting.MeetingCoordinator(self.state, mirror=self.mirror)
        self.key = state_module.bucket_key(OWNER, CHAT)
        self.owner = types.SimpleNamespace(id=OWNER, email=MAILS[0])
        self.posted = []
        self.events = []
        self.files = []
        self.replies = []
        self.lost_history = False
        self.conflict = False
        self.invalid_permission = False
        self.sender = AGENT
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        self.addAsyncCleanup(self.client.aclose)
        self.graph = graph_module.MeetingGraph(self.client, "delegated-agent-token", AGENT, TENANT)

    def handle(self, request):
        import json

        self.assertEqual(request.headers["Authorization"], "Bearer delegated-agent-token")
        relative = request.url.path.removeprefix("/v1.0")
        body = json.loads(request.content) if request.content and request.method != "PUT" else {}
        if relative == "/me":
            return httpx.Response(200, json={"id": self.sender})
        if relative in {f"/chats/{CHAT}", f"/chats/{TARGET}"}:
            return httpx.Response(200, json={"id": relative.split("/")[-1], "chatType": "oneOnOne"})
        if relative.endswith("/members"):
            return httpx.Response(200, json={"value": [
                {"userId": user, "tenantId": TENANT, "roles": ["owner"]}
                for user in (AGENT, OWNER if CHAT in relative else PARTICIPANT)
            ]})
        if relative.endswith("/getSchedule"):
            self.assertEqual(body["schedules"], MAILS)
            count = int((datetime.fromisoformat(body["endTime"]["dateTime"]) -
                         datetime.fromisoformat(body["startTime"]["dateTime"])).total_seconds() // 300)
            views = ["0" * count, ("2" if self.conflict else "0") * count]
            return httpx.Response(200, json={"value": [
                {"scheduleId": address, "availabilityView": view} for address, view in zip(MAILS, views)
            ]})
        if request.method == "PUT":
            self.files.append(request.content)
            return httpx.Response(201, json={"id": "material", "size": len(request.content)})
        if relative == "/chats":
            self.assertEqual({row["user@odata.bind"].split("'")[1] for row in body["members"]}, {AGENT, PARTICIPANT})
            return httpx.Response(201, json={"id": TARGET})
        if relative.endswith("/messages"):
            if request.method == "POST":
                self.posted.append(body)
                return httpx.Response(201, json={"id": "probe", "createdDateTime": NOW.isoformat()})
            self.assertEqual(request.url.params["$orderby"], "createdDateTime desc")
            return httpx.Response(200, json={"value": self.replies + ([] if self.lost_history else [{
                "id": "probe", "createdDateTime": NOW.isoformat(), "from": {"user": {"id": AGENT}},
            }])})
        if relative.endswith("/createLink"):
            self.assertEqual(body, {"type": "view", "scope": "users"})
            return httpx.Response(201, json={"link": {"scope": "users", "webUrl": "https://example.invalid/material"}})
        if "/permission" in relative:
            permission = {"id": "share", "roles": ["read"], "link": {
                "scope": "users", "webUrl": "https://example.invalid/material",
            }, "grantedToIdentitiesV2": [{"user": {"id": user}} for user in
                                        ([OWNER] if self.invalid_permission else [OWNER, PARTICIPANT])]}
            if relative.endswith("/grant"):
                self.assertEqual({entry["objectId"] for entry in body["recipients"]}, {OWNER, PARTICIPANT})
            return httpx.Response(200, json=permission if relative.endswith("/share") else {"value": [permission]})
        if relative == "/me/events" and request.method == "POST":
            self.events.append(body)
            return httpx.Response(201, json={"id": "event"})
        if relative == "/me/events/event":
            return httpx.Response(200, json={**self.events[-1], "id": "event",
                                            "onlineMeeting": {"joinUrl": "https://example.invalid/join"},
                                            "isOrganizer": True, "isCancelled": False})
        self.fail(f"unexpected Graph request {request.method} {relative}")

    async def propose_and_probe(self, *, material=False, fallback=1):
        async def token(_scope):
            return "work-iq-agent-token"

        async def find(_token, agent, query, _limit, **kwargs):
            self.assertEqual(agent, AGENT)
            return ([{"id": PARTICIPANT, "displayName": "Test Participant", "mail": MAILS[1]}]
                    if query == "participant" else [])

        with patch.object(meeting, "search_internal_people", find):
            params = meeting.PrepareMeeting(
                person="姓", subject="Synthetic meeting", start=NOW + timedelta(hours=1),
                end=NOW + timedelta(hours=3),
            )
            text = "姓との会議を調整。画像を添付" if material else "姓との会議を調整"
            no_match = await self.meeting.prepare(
                self.graph, activity(text, "origin"), self.owner, token,
                [(b"synthetic-image", "image/png")] if material else [], "UTC", params,
            )
            self.assertIn("一意に確認できません", no_match)
            proposal = await self.meeting.resolve_pending(
                self.graph, activity("participant", "clarification"), self.owner, token,
            )
        row, _ = await self.state.read(self.key)
        self.assertIn(row["id"], proposal)
        self.assertEqual(len(row["slots"]), 3)
        self.assertEqual(self.posted, [])
        wrong = await self.meeting.on_message(
            self.graph, activity("直接 wrong さんに確認して。", "wrong"), self.owner,
        )
        self.assertIn("送信していません", wrong)
        approval = ("直接 participant さんに確認して。3分経っても返事がなかったら、1で確定しておいて。"
                    if fallback else f"打診 {row['id']}")
        await asyncio.gather(*[
            self.meeting.on_message(self.graph, activity(approval, "approval"), self.owner) for _ in range(2)
        ])
        self.assertEqual(len(self.posted), 1)
        waiting, _ = await self.state.read(self.key)
        self.assertEqual(graph_module.moment(waiting["next_run"]) - NOW, timedelta(minutes=3))
        return waiting

    async def claim(self, row):
        return await self.meeting.claim(self.key, row["run_token"], CHAT, AGENT)

    async def test_no_reply_books_once_with_two_participants_and_generated_material(self):
        row = await self.propose_and_probe(material=True)
        self.assertEqual(self.files, [b"synthetic-image"])
        self.clock += timedelta(minutes=2, seconds=59)
        self.assertIsNone(await self.claim(row))
        self.clock += timedelta(seconds=1)
        claimed = await asyncio.gather(self.claim(row), self.claim(row))
        self.assertEqual(sum(value is not None for value in claimed), 1)
        stage, detail, event_id = await self.meeting.complete(self.graph, row)
        await self.meeting.finish(row, stage, event_id)
        self.assertEqual((stage, event_id), ("invite-verified", "event"))
        self.assertIn("出欠は未回答", detail)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0]["transactionId"], row["id"])
        self.assertIn("https://example.invalid/material", self.events[0]["body"]["content"])
        self.assertIsNone(await self.claim(row))
        mirrored = [call.kwargs for call in self.mirror.record.await_args_list]
        self.assertEqual([(entry["source"], entry["response"]) for entry in mirrored],
                         [("chat", "proposed"), ("chat", "deadline-registered"), ("schedule", "invite-verified")])
        for entry in mirrored:
            self.assertEqual(entry["query"], f"Meeting coordination: {row['id']}")
            self.assertEqual(entry["runtime_version"], "test-version")
            self.assertEqual(entry["conversation_id"], CHAT)
            self.assertNotIn(row["subject"], str(entry))

    async def test_unrecognized_reply_conflict_or_late_timer_never_book(self):
        row = await self.propose_and_probe()
        self.clock = NOW + timedelta(minutes=3)
        self.replies = [{"id": "reply", "createdDateTime": (NOW + timedelta(seconds=20)).isoformat(),
                         "body": {"content": "not available"}, "from": {"user": {"id": PARTICIPANT}}}]
        self.assertEqual((await self.meeting.complete(self.graph, row))[0], "reply-needs-review")
        self.replies, self.conflict = [], True
        self.assertEqual((await self.meeting.complete(self.graph, row))[0], "slot-no-longer-free")
        self.clock = NOW + timedelta(minutes=6)
        self.assertEqual((await self.meeting.complete(self.graph, row))[0], "timer-late")
        self.assertEqual(self.events, [])

    async def test_missing_history_or_unverified_material_blocks_invite(self):
        row = await self.propose_and_probe(material=True)
        self.clock = NOW + timedelta(minutes=3)
        self.lost_history = True
        with self.assertRaisesRegex(ValueError, "coverage"):
            await self.meeting.complete(self.graph, row)
        self.lost_history, self.invalid_permission = False, True
        with self.assertRaisesRegex(ValueError, "intended recipients"):
            await self.meeting.complete(self.graph, row)
        self.assertEqual(self.events, [])

    async def test_explicit_response_selects_slot_even_without_no_reply_permission(self):
        row = await self.propose_and_probe(fallback=0)
        self.clock = NOW + timedelta(minutes=3)
        self.assertEqual((await self.meeting.complete(self.graph, row))[0], "no-approved-slot")
        self.replies = [{"id": "reply", "createdDateTime": (NOW + timedelta(seconds=30)).isoformat(),
                         "body": {"content": f"<p>{row['id']} 2</p>"}, "from": {"user": {"id": PARTICIPANT}}}]
        self.assertEqual((await self.meeting.complete(self.graph, row))[0], "invite-verified")
        self.assertEqual(self.events[0]["start"]["dateTime"], row["slots"][1][0].removesuffix("+00:00"))


if __name__ == "__main__":
    unittest.main()
