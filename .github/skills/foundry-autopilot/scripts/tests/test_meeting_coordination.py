import asyncio
import copy
import importlib
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import httpx

from overlay_fixtures import semantic_scope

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
        self.data = {}

    async def read(self, key):
        return copy.deepcopy(self.data.get(key))

    async def save(self, key, row, etag):
        current = self.data.get(key, (None, None))[1]
        if etag != current:
            return False
        self.data[key] = (copy.deepcopy(row), str(int(current or "0") + 1))
        return True


class MeetingStateBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_and_update_conflicts_use_the_real_sdk_error_types(self):
        from azure.ai.agentserver.core.storage import FoundryStorageConflictError, FoundryStoragePreconditionError

        with patch.dict(os.environ, {"FOUNDRY_HOSTING_ENVIRONMENT": "hosted"}):
            state = state_module.MeetingState(None)
        self.addAsyncCleanup(state.close)
        bucket = state_module.bucket_key(OWNER, CHAT)
        waiting, booking = {"stage": "waiting"}, {"stage": "booking"}
        store = types.SimpleNamespace(
            create_item=AsyncMock(side_effect=[None, FoundryStorageConflictError("duplicate")]),
            get_item=AsyncMock(side_effect=[
                types.SimpleNamespace(value=waiting, etag="v1"),
                types.SimpleNamespace(value=booking, etag=""),
            ]),
            set_item=AsyncMock(side_effect=[None, FoundryStoragePreconditionError("stale")]),
        )
        with patch.object(state.rows, "_get", new=AsyncMock(return_value=store)):
            self.assertTrue(await state.save(bucket, waiting, None))
            self.assertFalse(await state.save(bucket, waiting, None))
            row, etag = await state.read(bucket)
            self.assertEqual(row, waiting)
            self.assertTrue(await state.save(bucket, booking, etag))
            self.assertFalse(await state.save(bucket, booking, etag))
            store.set_item.assert_awaited_with(bucket, booking, if_match="v1")
            with self.assertRaisesRegex(RuntimeError, "concurrency token"):
                await state.read(bucket)

    def test_unhosted_runtime_cannot_use_ephemeral_sdk_storage(self):
        with patch.dict(os.environ, {"FOUNDRY_HOSTING_ENVIRONMENT": ""}), \
                self.assertRaisesRegex(RuntimeError, "hosted state storage"):
            state_module.MeetingState(None)


class MeetingTimerTests(unittest.TestCase):
    def test_regular_schedule_is_unchanged(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "scripts"))
        from provision_schedule_trigger import workflow_body

        with patch.dict(os.environ, {"FOUNDRY_PROJECT_ENDPOINT": "https://example.com/api/projects/test"}):
            timer = workflow_body("eastus", 15, "test-agent")
            self.assertEqual(timer["properties"]["definition"]["triggers"]["Every_tick"]["recurrence"]["interval"], 15)

    def test_scaffolded_acceptance_can_plan_a_routine_from_an_independent_project(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "scripts"))
        from scaffold_ai_teammate import build_plan, copy_first_stage

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            (target / "regression").mkdir()
            decisions = {"agentName": "test-agent", "displayName": "Test Agent", "preset": "full"}
            copy_first_stage(ROOT, build_plan(decisions, target), decisions)
            env = {key: value for key, value in os.environ.items()
                   if key not in {"FOUNDRY_AUTOPILOT_SKILL_ROOT", "PYTHONPATH"}}
            env["PYTHONIOENCODING"] = "utf-8"
            result = subprocess.run(
                [sys.executable, str(target / "scripts" / "test_meeting_coordination_live.py"),
                 "--without-materials"],
                cwd=target, env=env, capture_output=True, encoding="utf-8", timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("one-shot Foundry routine", result.stdout)


class MeetingDeadlineTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.key, self.request_id = "a" * 64, "m-0123456789ab"
        self.endpoint = "https://example.services.ai.azure.com/api/projects/test"
        self.row = {"key": self.key, "id": self.request_id, "subject": "private", "run_token": "x" * 32,
                    "next_run": NOW.replace(microsecond=200000).isoformat()}
        credential = types.SimpleNamespace(get_token=AsyncMock(return_value=types.SimpleNamespace(token="mi-token")))
        with patch.dict(os.environ, {"FOUNDRY_PROJECT_ENDPOINT": self.endpoint, "FOUNDRY_AGENT_NAME": "test-agent"}):
            self.routine = state_module.MeetingDeadline(credential)

    def test_invocations_normalize_single_json_routine_input_wrapper(self):
        host_module = importlib.import_module(f"{PACKAGE.__name__}.schedule_host")
        payload = {"type": state_module.WAKE_TYPE, "key": self.key, "request_id": self.request_id}
        supported = (state_module.WAKE_TYPE, "schedule_op", "schedule_tick")
        wrapped = {"type": state_module.ROUTINE_ACTION, "input": payload}

        self.assertEqual(host_module._normalize_invocation_body(payload, supported), payload)
        self.assertEqual(host_module._normalize_invocation_body(wrapped, supported), payload)
        self.assertEqual(host_module._normalize_invocation_body({"input": json.dumps(payload)}, supported), payload)
        self.assertEqual(host_module._normalize_invocation_body(json.dumps(wrapped), supported), payload)
        ambiguous = {"input": payload, "payload": payload}
        self.assertEqual(host_module._normalize_invocation_body(ambiguous, supported), ambiguous)

    async def test_real_http_invocations_accept_json_and_reject_invalid_json(self):
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer

        host_module = importlib.import_module(f"{PACKAGE.__name__}.schedule_host")
        book = types.SimpleNamespace(list_for=AsyncMock(return_value=[]))
        host = types.SimpleNamespace(
            agent_instance=types.SimpleNamespace(schedule_book=book),
            agent_app=types.SimpleNamespace(activity=Mock(return_value=lambda handler: handler)),
            auth_handler_name=None,
        )
        app = web.Application()
        host_module.register_schedule_routes(app, host)
        with patch.object(host_module, "OP_IDLE_SECONDS", 0), \
                patch.object(host_module, "stop_own_session", new_callable=AsyncMock):
            async with TestClient(TestServer(app)) as client:
                payload = {"type": "schedule_op", "op": "list", "args": {"owner_id": OWNER}}
                response = await client.post("/invocations", json=payload)
                self.assertEqual(response.status, 200)
                self.assertEqual(await response.json(), {"schedules": []})
                book.list_for.assert_awaited_once_with(OWNER)
                response = await client.post("/invocations", data="{", headers={"Content-Type": "application/json"})
                self.assertEqual(response.status, 400)
                await asyncio.sleep(0)

    async def test_registration_reads_back_one_native_timer_and_never_stores_the_activity_token(self):
        saved = {}
        drift = False
        exists = False
        writes = []

        def service(request):
            self.assertEqual(str(request.url), f"{self.endpoint}/routines/meeting-deadline-{self.request_id}?api-version=v1")
            self.assertEqual(request.headers["Authorization"], "Bearer mi-token")
            if request.method == "PUT":
                body = json.loads(request.content)
                writes.append(body)
                self.assertEqual(body["triggers"], {"deadline": {"type": "timer", "at": int(NOW.timestamp()) + 1}})
                self.assertEqual(body["authorization"], {"identity": "agent"})
                self.assertEqual(body["action"], {"type": "invoke_agent_invocations_api", "agent_name": "test-agent",
                                                 "input": {"type": state_module.WAKE_TYPE, "key": self.key,
                                                           "request_id": self.request_id}})
                saved.update(body, name=f"meeting-deadline-{self.request_id}")
                if drift:
                    saved["authorization"]["identity"] = "creator"
                return httpx.Response(200, json=saved)
            return httpx.Response(200, json=saved) if saved or exists else httpx.Response(404)

        for mode in ("native", "wrong-identity", "existing"):
            saved.clear()
            drift, exists = mode == "wrong-identity", mode == "existing"
            async with httpx.AsyncClient(transport=httpx.MockTransport(service)) as client:
                context = AsyncMock()
                context.__aenter__.return_value = client
                with patch.object(state_module.httpx, "AsyncClient", return_value=context):
                    if drift or exists:
                        with self.assertRaisesRegex(RuntimeError, "did not match|reserve"):
                            await self.routine.register(self.row)
                    else:
                        await self.routine.register(self.row)
        self.assertEqual(len(writes), 2)

    async def test_queued_or_manual_attempt_does_not_authorize_activity(self):
        run = {"attempt_source": "timer_delivery", "trigger_type": "timer", "trigger_name": "deadline",
               "action_type": state_module.ROUTINE_ACTION, "scheduled_fire_at": int(NOW.timestamp()) + 1}
        get = AsyncMock(side_effect=[
            httpx.Response(200, json={"data": [{**run, "phase": "queued"}]}, request=httpx.Request("GET", self.endpoint)),
            httpx.Response(200, json={"data": [{**run, "phase": "dispatching", "attempt_source": "manual_dispatch"}]},
                           request=httpx.Request("GET", self.endpoint)),
            httpx.Response(200, json={"data": [{**run, "phase": "dispatching"}]}, request=httpx.Request("GET", self.endpoint)),
        ])
        client = AsyncMock()
        client.__aenter__.return_value = types.SimpleNamespace(get=get)
        with patch.object(state_module.httpx, "AsyncClient", return_value=client):
            self.assertFalse(await self.routine.verify_dispatch(self.row))
            self.assertFalse(await self.routine.verify_dispatch(self.row))
            self.assertTrue(await self.routine.verify_dispatch(self.row))

    async def test_invocations_dispatch_only_the_redeemable_meeting(self):
        host_module = importlib.import_module(f"{PACKAGE.__name__}.schedule_host")
        row = {**self.row, "run_token": "x" * 32}
        pending = AsyncMock(side_effect=[None, row, row])
        verify = AsyncMock(side_effect=[False, True])
        coordinator = types.SimpleNamespace(pending_routine=pending,
                                            deadline=types.SimpleNamespace(verify_dispatch=verify))
        host = types.SimpleNamespace(
            agent_instance=types.SimpleNamespace(meeting_coordinator=coordinator),
            agent_app=types.SimpleNamespace(activity=Mock(return_value=lambda handler: handler)),
            auth_handler_name=None,
        )
        app = types.SimpleNamespace(router=types.SimpleNamespace(add_post=Mock()))
        host_module.register_schedule_routes(app, host)
        _, invocations = app.router.add_post.call_args.args
        request = types.SimpleNamespace(json=AsyncMock(side_effect=[
            ValueError("private request body"),
            {"type": "meeting_state", "payload": {"op": "save"}},
            {"type": state_module.ROUTINE_ACTION,
             "input": {"type": state_module.WAKE_TYPE, "key": self.key, "request_id": self.request_id}},
            {"input": {"type": state_module.WAKE_TYPE, "key": self.key, "request_id": self.request_id,
                       "private": "do-not-log-this"},
             "payload": {"type": state_module.WAKE_TYPE, "key": self.key, "request_id": self.request_id}},
            {"type": state_module.WAKE_TYPE, "key": self.key, "token": "x" * 32},
            *[{"type": state_module.WAKE_TYPE, "key": self.key, "request_id": self.request_id}] * 2,
        ]), content_type="private-content-type")
        with patch.object(host_module, "OP_IDLE_SECONDS", 0), \
                patch.object(host_module, "stop_own_session", new_callable=AsyncMock), \
                patch.object(host_module, "post_run_event", new_callable=AsyncMock) as send:
            with self.assertLogs(host_module.logger, level="WARNING") as captured:
                self.assertEqual((await invocations(request)).status, 400)
            self.assertIn("error=invalid_json", captured.output[0])
            self.assertNotIn("private request body", captured.output[0])
            self.assertNotIn("private-content-type", captured.output[0])
            with self.assertLogs(host_module.logger, level="WARNING"):
                self.assertEqual((await invocations(request)).status, 400)
            pending.assert_not_awaited()
            self.assertEqual((await invocations(request)).status, 409)
            pending.assert_awaited_once_with(self.key, self.request_id)
            verify.assert_not_awaited()
            with self.assertLogs(host_module.logger, level="WARNING") as captured:
                self.assertEqual((await invocations(request)).status, 400)
            self.assertIn("object{input:object{type:string,other:3},payload:object{type:string,other:2}}",
                          captured.output[0])
            self.assertNotIn("do-not-log-this", captured.output[0])
            self.assertNotIn("private-content-type", captured.output[0])
            self.assertEqual((await invocations(request)).status, 400)
            self.assertEqual((await invocations(request)).status, 503)
            send.assert_not_awaited()
            self.assertEqual((await invocations(request)).status, 200)
            pending.assert_awaited_with(self.key, self.request_id)
            send.assert_awaited_once()
            self.assertEqual(send.await_args.args[0], {**row, "id": self.key})
            self.assertEqual(send.await_args.kwargs, {"event": state_module.RUN_EVENT})
            await asyncio.sleep(0)
            await asyncio.sleep(0)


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
                                  "MEETING_COORDINATION_MANUAL_ONLY": "false",
                                  "FOUNDRY_AGENT_VERSION": "test-version"}).start()
        self.state = CompareAndSet()
        self.mirror = types.SimpleNamespace(record=AsyncMock())
        self.deadline = types.SimpleNamespace(register=AsyncMock())
        self.meeting = meeting.MeetingCoordinator(self.state, deadline=self.deadline, mirror=self.mirror)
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
        self.next_page = False
        self.roster_next_page = False
        self.work_iq_calls = []
        self.invalid_invite = False
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        self.addAsyncCleanup(self.client.aclose)
        patch.object(graph_module, "work_iq_payload", self.work_iq).start()
        self.graph = graph_module.MeetingGraph(self.client, AGENT, TENANT, "work-iq-agent-token")

    async def work_iq(self, token, agent, tool, args):
        self.assertEqual((token, agent), ("work-iq-agent-token", AGENT))
        path = args["entityUrls"][0] if tool == "fetch" else args.get("parentUrl", args.get("actionUrl"))
        self.work_iq_calls.append((tool, path))
        if tool == "create_entity":
            body = json.loads(args["jsonBody"])
            if path == "/chats":
                self.assertEqual({row["user@odata.bind"].split("'")[1] for row in body["members"]}, {AGENT, PARTICIPANT})
                data = {"id": TARGET}
            elif path == f"/chats/{TARGET}/messages":
                self.posted.append(body)
                data = {"id": "probe", "createdDateTime": NOW.isoformat(), "from": {"user": {"id": AGENT}}}
            elif path == "/me/events":
                self.events.append(body)
                data = {} if self.invalid_invite else {"id": "event"}
            else:
                self.fail(f"unexpected Work IQ create {path}")
            return {"statusCode": 201, "data": data}
        if tool == "do_action" and path == "/me/calendar/getSchedule":
            return {"statusCode": 200, "data": self.schedule(json.loads(args["jsonBody"]))}
        if tool == "fetch" and path == "/me?$select=id":
            data = {"id": self.sender}
        elif tool == "fetch" and path in {f"/chats/{CHAT}", f"/chats/{TARGET}"}:
            data = {"id": path.rsplit("/", 1)[-1], "chatType": "oneOnOne"}
        elif tool == "fetch" and path in {f"/chats/{CHAT}/members", f"/chats/{TARGET}/members"}:
            data = {"value": [
                {"userId": user, "tenantId": TENANT, "roles": ["owner"], "email": MAILS[0]}
                for user in (AGENT, OWNER if CHAT in path else PARTICIPANT)
            ]}
            if self.roster_next_page:
                data["@odata.nextLink"] = "https://example.invalid/next"
        elif tool == "fetch" and path == f"/me/chats/{TARGET}/messages?$orderby=createdDateTime%20desc&$top=10":
            rows = self.replies + ([] if self.lost_history else [{
                "id": "probe", "createdDateTime": NOW.isoformat(), "from": {"user": {"id": AGENT}},
            }])
            data = {"value": sorted(rows, key=lambda message: message["createdDateTime"], reverse=True)}
            if self.next_page:
                data["@odata.nextLink"] = "https://graph.microsoft.com/example?skiptoken=test"
        elif tool == "fetch" and path == "/me/events/event":
            data = {**self.events[-1], "id": "event", "onlineMeeting": {"joinUrl": "https://example.invalid/join"},
                    "isOrganizer": True, "isCancelled": False}
        else:
            self.fail(f"unexpected Work IQ call {tool} {path}")
        return {"results": [{"data": data, "statusCode": 200}]}

    def schedule(self, body):
        self.assertEqual(body["schedules"], MAILS)
        count = int((datetime.fromisoformat(body["endTime"]["dateTime"]) -
                     datetime.fromisoformat(body["startTime"]["dateTime"])).total_seconds() // 300)
        views = ["0" * count, ("2" if self.conflict else "0") * count]
        return {"value": [
            {"scheduleId": address, "availabilityView": view} for address, view in zip(MAILS, views)
        ]}

    def handle(self, request):
        self.fail(f"unexpected Graph request {request.method}")

    async def meeting_reply(self, text, message_id, *, decision, slot=None, **selection):
        interpret = AsyncMock(return_value={"slot": slot})
        with semantic_scope(PACKAGE.__name__, text, meeting_decision=decision, interpreter=interpret, **selection):
            return await self.meeting.on_message(self.graph, activity(text, message_id), self.owner)

    async def complete(self, row, *, slot=None):
        interpret = AsyncMock(return_value={"slot": slot})
        with semantic_scope(PACKAGE.__name__, "Resume the verified meeting task.", interpreter=interpret):
            return await self.meeting.complete(self.graph, row)

    async def propose_and_probe(self, *, material=False, fallback=1, registered=True, manual=False):
        async def find(token, agent, query, _limit, **kwargs):
            self.assertEqual((token, agent), ("work-iq-agent-token", AGENT))
            return ([{"id": PARTICIPANT, "displayName": "Test Participant", "mail": MAILS[1]}]
                    if query == "participant" else [])

        with patch.object(meeting, "search_internal_people", find):
            params = meeting.PrepareMeeting(
                person="姓", subject="Synthetic meeting", start=NOW + timedelta(hours=1),
                end=NOW + timedelta(hours=3),
            )
            text = "姓との会議を調整。画像を添付" if material else "姓との会議を調整"
            no_match = await self.meeting.prepare(
                self.graph, activity(text, "origin"), self.owner,
                [(b"synthetic-image", "image/png")] if material else [], "UTC", params,
            )
            self.assertIn("一意に確認できません", no_match)
            with semantic_scope(PACKAGE.__name__, "participant", meeting_followup=True,
                                meeting_participant="participant"):
                proposal = await self.meeting.resolve_pending(
                    self.graph, activity("participant", "clarification"), self.owner,
                )
        row, _ = await self.state.read(self.key)
        self.assertIn("Test Participant", proposal)
        self.assertNotIn(row["id"], proposal)
        self.assertEqual(len(row["slots"]), 3)
        self.assertEqual(self.posted, [])
        self.deadline.register.assert_not_awaited()
        wrong = await self.meeting_reply("直接 wrong さんに確認して。", "wrong", decision="probe",
                                         meeting_participant="wrong")
        self.assertIn("送信していません", wrong)
        approval = ("直接 participant さんに確認して。3分経っても返事がなかったら、1で確定しておいて。"
                    if fallback else f"打診 {row['id']}")
        if manual:
            approval = f"打診 {row['id']} 手動確認"
        await asyncio.gather(*[
            self.meeting_reply(approval, "approval", decision="probe", meeting_manual=manual,
                               meeting_fallback=0 if manual else fallback) for _ in range(2)
        ])
        self.assertEqual(len(self.posted), 1)
        waiting, _ = await self.state.read(self.key)
        if manual:
            self.deadline.register.assert_not_awaited()
            self.assertEqual(waiting["stage"], "manual-waiting")
            self.assertEqual(waiting["run_token"], "")
            return waiting
        self.deadline.register.assert_awaited_once_with({**waiting, "stage": "registering"})
        self.assertEqual(waiting["stage"], "waiting" if registered else "registering")
        self.assertEqual(graph_module.moment(waiting["next_run"]) - NOW, timedelta(minutes=3))
        return waiting

    async def claim(self, row):
        return await self.meeting.claim(self.key, row["run_token"], CHAT, AGENT)

    async def test_manual_reply_after_three_minutes_books_once_without_a_timer(self):
        row = await self.propose_and_probe(manual=True)
        command = f"返信確認 {row['id']}"
        self.assertIn("まだ確認できません", await self.meeting_reply(command, "check-before-reply", decision="check"))
        self.assertEqual((await self.state.read(self.key))[0]["stage"], "manual-waiting")
        self.clock += timedelta(minutes=6)
        self.replies = [{"id": "manual-reply", "createdDateTime": self.clock.isoformat(),
                         "body": {"content": f"{row['id']} 2"}, "from": {"user": {"id": PARTICIPANT}}}]
        results = await asyncio.gather(*[
            self.meeting_reply(command, f"check-{index}", decision="check", slot=2)
            for index in range(2)
        ])
        self.assertTrue(any("候補2" in result for result in results))
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0]["start"]["dateTime"],
                         graph_module.graph_utc(graph_module.moment(row["slots"][1][0]))["dateTime"])
        self.deadline.register.assert_not_awaited()
        self.assertEqual((await self.state.read(self.key))[0]["stage"], "invite-verified")
        self.assertTrue(all(call.kwargs["source"] == "chat" for call in self.mirror.record.await_args_list))

    async def test_manual_mode_does_not_invite_for_wrong_request_or_ambiguous_reply(self):
        row = await self.propose_and_probe(manual=True)
        self.assertIn("ありません", await self.meeting_reply("返信確認 m-000000000000", "wrong", decision="check"))
        self.replies = [{"id": "reply", "createdDateTime": (NOW + timedelta(seconds=20)).isoformat(),
                         "body": {"content": "not available"}, "from": {"user": {"id": PARTICIPANT}}}]
        self.assertIn("確定できない", await self.meeting_reply(f"返信確認 {row['id']}", "check", decision="check"))
        self.assertEqual(self.events, [])
        self.assertEqual((await self.state.read(self.key))[0]["stage"], "reply-needs-review")

    async def test_manual_expiration_does_not_send_and_manual_only_rejects_timed_approval(self):
        row = await self.propose_and_probe(manual=True)
        self.clock += timedelta(minutes=16)
        self.assertIn("有効期限", await self.meeting_reply(f"返信確認 {row['id']}", "expired", decision="check"))
        self.assertEqual(self.events, [])
        self.clock = NOW
        proposed = {**row, "stage": "proposed"}
        request = f"打診 {row['id']} 3分無返信なら候補1"
        with (patch.dict(os.environ, {"MEETING_COORDINATION_MANUAL_ONLY": "true"}),
              semantic_scope(PACKAGE.__name__, request, meeting_decision="probe", meeting_fallback=1)):
            self.assertIn("手動確認専用", await self.meeting.approve(
                self.graph, self.key, proposed, "unused", request, "timer"))
            self.assertIsNone(await self.meeting.pending_routine(self.key, row["id"]))
        self.assertEqual(len(self.posted), 1)
        self.deadline.register.assert_not_awaited()

    async def test_no_reply_books_once_with_two_participants(self):
        row = await self.propose_and_probe()
        self.clock += timedelta(minutes=2, seconds=59)
        self.assertIsNone(await self.meeting.pending_routine(self.key, row["id"]))
        self.assertIsNone(await self.meeting.pending_deadline(self.key, row["run_token"]))
        self.assertIsNone(await self.claim(row))
        self.clock += timedelta(seconds=1)
        self.assertIsNone(await self.meeting.pending_routine(self.key, "m-223456789abc"))
        self.assertEqual(await self.meeting.pending_routine(self.key, row["id"]), row)
        self.assertIsNone(await self.meeting.pending_deadline(self.key, "x" * 32))
        self.assertEqual((await self.meeting.pending_deadline(self.key, row["run_token"]))[0], row)
        claimed = await asyncio.gather(self.claim(row), self.claim(row))
        self.assertEqual(sum(value is not None for value in claimed), 1)
        stage, detail, event_id = await self.complete(row)
        await self.meeting.finish(row, stage, event_id)
        self.assertEqual((stage, event_id), ("invite-verified", "event"))
        self.assertIn("出欠は未回答", detail)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0]["transactionId"], row["id"])
        self.assertIsNone(await self.claim(row))
        mirrored = [call.kwargs for call in self.mirror.record.await_args_list]
        self.assertEqual([(entry["source"], entry["response"]) for entry in mirrored],
                         [("chat", "proposed"), ("chat", "deadline-registered"), ("schedule", "invite-verified")])
        for entry in mirrored:
            self.assertEqual(entry["query"], f"Meeting coordination: {row['id']}")
            self.assertEqual(entry["runtime_version"], "test-version")
            self.assertEqual(entry["conversation_id"], CHAT)
            self.assertNotIn(row["subject"], str(entry))

    async def test_uncertain_routine_registration_never_arms_the_meeting(self):
        self.deadline.register.side_effect = RuntimeError("Unknown routine creation result")
        row = await self.propose_and_probe(registered=False)
        self.clock += timedelta(minutes=3)
        self.assertIsNone(await self.meeting.pending_routine(self.key, row["id"]))
        self.assertIsNone(await self.claim(row))
        self.assertEqual(self.events, [])

    async def test_unrecognized_reply_conflict_or_late_timer_never_book(self):
        row = await self.propose_and_probe()
        self.clock = NOW + timedelta(minutes=3)
        self.replies = [{"id": "reply", "createdDateTime": (NOW + timedelta(seconds=20)).isoformat(),
                         "body": {"content": "not available"}, "from": {"user": {"id": PARTICIPANT}}}]
        self.assertEqual((await self.complete(row))[0], "reply-needs-review")
        self.replies, self.conflict = [], True
        self.assertEqual((await self.complete(row))[0], "slot-no-longer-free")
        self.clock = NOW + timedelta(minutes=6)
        self.assertEqual((await self.complete(row))[0], "timer-late")
        self.assertEqual(self.events, [])

    async def test_missing_history_blocks_invite(self):
        row = await self.propose_and_probe()
        self.clock = NOW + timedelta(minutes=3)
        self.lost_history = True
        with self.assertRaisesRegex(ValueError, "coverage"):
            await self.complete(row)
        self.assertEqual(self.events, [])

    async def test_material_request_does_not_send_or_drop_material(self):
        params = meeting.PrepareMeeting(
            person="姓", subject="Synthetic meeting", start=NOW + timedelta(hours=1),
            end=NOW + timedelta(hours=3),
        )
        result = await self.meeting.prepare(
            self.graph, activity("姓との会議を調整。画像を添付", "origin"), self.owner,
            [(b"synthetic-image", "image/png")], "UTC", params,
        )
        self.assertIn("資料を外して打診・招待することはしません", result)
        self.assertEqual(self.posted, [])
        self.assertEqual(self.events, [])

    async def test_work_iq_chat_verification_rejects_wrong_agent_and_incomplete_roster(self):
        self.sender = OWNER
        with self.assertRaisesRegex(ValueError, "identity"):
            await self.graph.verify_chat(CHAT, OWNER)
        self.sender = AGENT
        self.roster_next_page = True
        with self.assertRaisesRegex(ValueError, "identity"):
            await self.graph.verify_chat(CHAT, OWNER)

    async def test_requester_is_resolved_from_work_iq_roster(self):
        request = activity("会議を調整", "request")
        request.type, request.channel_id = "message", "msteams"
        request.from_property = types.SimpleNamespace(aad_object_id=OWNER)
        request.conversation.conversation_type = "personal"
        requester = await self.graph.requester(request, {"example.com"})
        self.assertEqual((requester.id, requester.email), (OWNER, MAILS[0]))
        with self.assertRaisesRegex(ValueError, "internal member"):
            await self.graph.requester(request, {"another.example"})

    async def test_graph_token_is_only_requested_for_the_opt_in(self):
        token = AsyncMock(side_effect=["work-iq-agent-token", "work-iq-agent-token", None])
        with patch.dict(os.environ, {"AGENTIC_USER_ID": AGENT,
                                     "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID": TENANT,
                                     "MEETING_GRAPH_ASSIST_ENABLED": "false"}):
            route = await self.meeting.graph(self.client, token)
        self.assertEqual(route.agent, AGENT)
        token.assert_awaited_once_with(meeting.WORK_IQ_SCOPE)
        with patch.dict(os.environ, {"MEETING_GRAPH_ASSIST_ENABLED": "true"}):
            with self.assertRaisesRegex(ValueError, "Graph token is unavailable"):
                await self.meeting.graph(self.client, token)
        self.assertEqual(token.await_args.args, ("https://graph.microsoft.com/.default",))

    async def test_manual_offer_preserves_participant_and_hides_timer_commands(self):
        row = await self.propose_and_probe(manual=True)
        with patch.dict(os.environ, {"MEETING_COORDINATION_MANUAL_ONLY": "true"}):
            proposal = meeting.offer(row)
        self.assertIn(f"（{MAILS[1]}）との共通空き（UTC）", proposal)
        self.assertIn("手動で確認したい", proposal)
        self.assertNotIn(row["id"], proposal)
        self.assertNotIn("3分間無返信", proposal)

    async def test_opt_in_graph_writes_only_and_requires_hired_identity(self):
        calls = []
        identity = OWNER
        denied = False

        def handle(request):
            self.assertEqual(request.headers["Authorization"], "Bearer agent-graph")
            calls.append((request.method, request.url.path))
            if request.method == "GET":
                return httpx.Response(200, json={"id": identity})
            if request.url.path.endswith("/messages"):
                return httpx.Response(403) if denied else httpx.Response(201, json={
                    "id": "probe", "createdDateTime": NOW.isoformat(), "from": {"user": {"id": AGENT}},
                })
            self.assertEqual(request.url.path, "/v1.0/chats")
            return httpx.Response(201, json={"id": TARGET})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            route = graph_module.MeetingGraph(client, AGENT, TENANT, "work-iq-agent-token",
                                              teams_write_token="agent-graph")
            with self.assertRaisesRegex(ValueError, "hired agent"):
                await route.ask({"participant": PARTICIPANT}, "Synthetic probe")
            self.assertEqual(calls, [("GET", "/v1.0/me")])
            identity = AGENT
            denied = True
            with self.assertRaises(httpx.HTTPStatusError):
                await route.ask({"participant": PARTICIPANT}, "Synthetic probe")
            denied = False
            self.assertEqual(await route.ask({"participant": PARTICIPANT}, "Synthetic probe"),
                             (TARGET, "probe", NOW))
        self.assertEqual(calls.count(("POST", f"/v1.0/chats/{TARGET}/messages")), 2)
        self.assertFalse(any(tool == "create_entity" for tool, _ in self.work_iq_calls))

    async def test_capped_work_iq_page_needs_a_timestamp_strictly_before_the_probe(self):
        row = await self.propose_and_probe()
        self.clock = NOW + timedelta(minutes=3)
        self.next_page = True
        self.replies = [{"id": f"own-{index}", "createdDateTime": NOW.isoformat(), "from": {"user": {"id": AGENT}}}
                        for index in range(9)]
        with self.assertRaisesRegex(ValueError, "coverage"):
            await self.complete(row)
        self.assertEqual(self.events, [])
        self.replies[-1]["createdDateTime"] = (NOW - timedelta(seconds=1)).isoformat()
        self.assertEqual((await self.complete(row))[0], "invite-verified")

    async def test_strict_work_iq_route_never_retries_an_unverified_create_on_graph(self):
        row = await self.propose_and_probe()
        self.clock = NOW + timedelta(minutes=3)
        self.invalid_invite = True
        with self.assertRaisesRegex(ValueError, "created calendar event ID"):
            await self.complete(row)
        self.assertIn(("do_action", "/me/calendar/getSchedule"), self.work_iq_calls)
        self.assertEqual(self.work_iq_calls.count(("create_entity", "/me/events")), 1)
        self.assertEqual(len(self.events), 1)
        self.assertNotIn(("fetch", "/me/events/event"), self.work_iq_calls)

    async def test_explicit_response_selects_slot_even_without_no_reply_permission(self):
        row = await self.propose_and_probe(fallback=0)
        self.clock = NOW + timedelta(minutes=3)
        self.assertEqual((await self.complete(row))[0], "no-approved-slot")
        self.replies = [{"id": "reply", "createdDateTime": (NOW + timedelta(seconds=30)).isoformat(),
                         "body": {"content": f"<p>{row['id']} 2</p>"}, "from": {"user": {"id": PARTICIPANT}}}]
        self.assertEqual((await self.complete(row, slot=2))[0], "invite-verified")
        self.assertEqual(self.events[0]["start"]["dateTime"], row["slots"][1][0].removesuffix("+00:00"))


if __name__ == "__main__":
    unittest.main()
