import io
import json
import re
import shutil
import subprocess
import unittest
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import quote, unquote

import httpx
from PIL import Image

import sys
import types

from overlay_fixtures import semantic_scope

PACKAGE = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
_package = types.ModuleType("_world_visualization_test_pkg")
_package.__path__ = [str(PACKAGE)]
sys.modules[_package.__name__] = _package
_interface = types.ModuleType(_package.__name__ + ".agent_interface")
_interface.AgentInterface = object
sys.modules[_interface.__name__] = _interface
_email = types.ModuleType(_package.__name__ + ".email_channel_compat")
_email.is_email_notification = lambda activity: False
sys.modules[_email.__name__] = _email
from _world_visualization_test_pkg import work_identity_visualization as visual
from _world_visualization_test_pkg import semantic_intent as semantic, skill_activation as ACTIVATION
from _world_visualization_test_pkg.work_identity_render import portrait, render

AGENT, USER, PERSON, TENANT, OTHER = [
    f"{i:08d}-0000-0000-0000-000000000000" for i in range(1, 6)
]
DM, GROUP, PRIVATE = "19:dm@thread.v2", "19:group@thread.v2", "19:private@thread.v2"
NOW = datetime.now(timezone.utc)
PROMPT = "Work IQであなた自身の働き方を調査し、インフォグラフィックとナレッジグラフを作成して"
RED, BLUE = (216, 31, 46), (30, 77, 198)


def photo(color, size=(128, 150)):
    file = io.BytesIO()
    Image.new("RGB", size, color).save(file, "PNG")
    return file.getvalue()


def user(identifier):
    return {"id": identifier, "displayName": "確認済みプロフィール", "userType": "Member",
            "userPrincipalName": f"{identifier}@example.com"}


def message(identifier, chat, author, age=1, **extra):
    return {"chatId": chat, "messageType": "message", "id": str(identifier),
            "createdDateTime": (NOW - timedelta(days=age)).isoformat(),
            "from": {"user": {"id": author}},
            "body": {"contentType": "html", "content": "<p>設計の実装とテストについて</p>"}, **extra}


class Services:
    def __init__(self):
        self.graph_calls = []
        self.work_calls = []
        self.mol = AGENT
        self.group_reads = 0
        self.change_after_first_delivery = False
        self.other_photo_status = 200

    def graph(self, request):
        path = unquote(request.url.path.removeprefix("/v1.0"))
        self.graph_calls.append(path)
        payload = None
        if path == "/me":
            payload = {"id": self.mol}
        elif path == "/me/photo/$value":
            return httpx.Response(200, headers={"Content-Type": "image/png"}, content=photo(RED))
        elif path == f"/users/{PERSON}/photo/$value":
            return httpx.Response(self.other_photo_status, headers={"Content-Type": "image/png"}, content=photo(BLUE))
        elif path.startswith("/chats/"):
            chat, _, endpoint = path.removeprefix("/chats/").partition("/")
            if endpoint == "members":
                if chat == GROUP:
                    self.group_reads += 1
                members = {DM: [AGENT, USER], GROUP: [AGENT, USER, PERSON], PRIVATE: [AGENT, PERSON, OTHER]}[chat]
                if chat == GROUP and self.change_after_first_delivery and self.group_reads >= 3:
                    members.remove(USER)
                payload = {"value": [
                    {"userId": key, "tenantId": TENANT, "roles": [],
                     "visibleHistoryStartDateTime": (NOW - timedelta(days=3)).isoformat()}
                    for key in members
                ]}
            else:
                payload = {"id": chat, "chatType": "oneOnOne" if chat == DM else "group"}
        return httpx.Response(200, json=payload) if payload is not None else httpx.Response(404)

    async def fetch(self, path):
        self.work_calls.append(path)
        path = unquote(path.partition("?")[0])
        if path == "/me":
            return user(AGENT)
        if path == "/me/chats":
            return {"value": [{"id": chat, "chatType": "group"} for chat in (PRIVATE, GROUP)]}
        if path == f"/me/chats/{DM}/messages":
            return {"value": [message(10, DM, USER), message(11, DM, AGENT)]}
        if path == f"/me/chats/{GROUP}/messages":
            return {"value": [
                message(12, GROUP, PERSON), message(12, GROUP, PERSON),
                message(13, GROUP, AGENT), message(14, GROUP, PERSON, age=5),
                message(15, GROUP, PERSON, deletedDateTime=NOW.isoformat()),
                message(16, GROUP, OTHER), message(17, GROUP, USER, age=0),
            ]}
        if path.startswith("/users/"):
            return user(path.split("/")[-1])
        raise AssertionError(f"Unexpected Work IQ fetch: {path}")

    def graph_client(self):
        return httpx.AsyncClient(base_url=visual.GRAPH, transport=httpx.MockTransport(self.graph))

    async def collect(self):
        async with self.graph_client() as client:
            return await visual.collect(self.fetch, client, "graph", DM, TENANT, AGENT, USER,
                                        {"example.com"}, NOW - timedelta(days=30), NOW)


class WorkIdentityVisualizationTests(unittest.TestCase):
    def test_visualization_requests_and_captions_are_not_work_evidence(self):
        source = visual.Source(DM, None, frozenset({AGENT, USER}))
        rows = [
            message(1, DM, USER, body={"content": "チームのナレッジグラフを作成して。"}),
            message(2, DM, USER, body={"content": "あなたの普段の仕事を画像にして"}),
            message(3, DM, AGENT, body={"content": "Work IQ：Teams 1件のチャット、出典を確認できます。"}),
            message(4, DM, USER, body={"content": "設計の実装とテストについて"}),
        ]
        result = visual.observations({"value": rows}, source, NOW - timedelta(days=30), NOW)
        self.assertEqual([item.message for item in result], ["4"])

    def test_requested_visualizations_activate_the_skill(self):
        requests = [
            "Work IQ を活用してあなた自身の働き方、人間関係、役割、活動内容、価値観を調査し、インフォグラフィックを日本語で作成してください。",
            "Autopilot 中心のナレッジグラフの画像を出力してください。",
            "Create a persona sketch of your work.",
        ]
        for request in requests:
            with self.subTest(request=request), semantic_scope(
                _package.__name__, request, skills=["work-identity-visualization"],
            ):
                _, names = ACTIVATION.activate_requested(
                    request, [PACKAGE.parent / "agent-skills"]
                )
                self.assertIn("work-identity-visualization", names)

    def test_everyday_requests_select_only_one_image(self):
        request = "あなたの普段の仕事を画像にして"
        with semantic_scope(_package.__name__, request, visualization_modes=["persona"], visualization_only=True):
            self.assertEqual(visual.requested_modes(request), ("persona",))
            self.assertTrue(visual.is_concise_persona_request(request))
            self.assertFalse(visual.requested_modes("別の人の普段の仕事を画像にして"))
        with semantic_scope(_package.__name__, request + "会議に添付して", visualization_modes=["persona"]):
            self.assertFalse(visual.is_concise_persona_request(request + "会議に添付して"))

    def test_unrelated_image_request_does_not_activate_the_skill(self):
        _, names = ACTIVATION.activate_requested(
            "青い空の画像を作って", [PACKAGE.parent / "agent-skills"]
        )
        self.assertNotIn("work-identity-visualization", names)
        with semantic_scope(_package.__name__, PROMPT, visualization_modes=["persona", "graph"]):
            self.assertEqual(visual.requested_modes(PROMPT), ("persona", "graph"))
        for request in ("顧客データのナレッジグラフを作って", "ナレッジグラフの作成方法を教えて"):
            self.assertFalse(visual.requested_modes(request))

    def test_team_graph_natural_request_is_distinct_from_persona(self):
        prompt = "チームのナレッジグラフを作成して。"
        with semantic_scope(_package.__name__, prompt, visualization_modes=["team-graph"], visualization_only=True):
            self.assertEqual(visual.requested_modes(prompt), ("team-graph",))
            self.assertTrue(visual.is_concise_team_graph_request(prompt))
        combined = "あなたの仕事の画像とチームのナレッジグラフを作成して"
        with semantic_scope(_package.__name__, combined, visualization_modes=["persona", "team-graph"]):
            self.assertEqual(visual.requested_modes(combined), ("persona", "team-graph"))
            self.assertFalse(visual.is_concise_team_graph_request(combined))

class WorkIdentityRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_document_delivery_keeps_other_results_without_the_model_denial(self):
        from _world_visualization_test_pkg.teammate_agent import _without_document_delivery_denials

        answer = "会議の候補時刻は10時です。資料は作成できませんでした。"
        self.assertEqual(_without_document_delivery_denials(answer), "会議の候補時刻は10時です。")

    async def test_host_connects_grounded_persona_to_image_service(self):
        from _world_visualization_test_pkg.teammate_agent import TeammateAgent
        from _world_visualization_test_pkg import image_tools, persona_image

        agent = object.__new__(TeammateAgent)
        agent._project_endpoint = "https://example.com"
        agent._credential = SimpleNamespace(get_token=AsyncMock(return_value=SimpleNamespace(token="token")))
        context = SimpleNamespace(activity=SimpleNamespace(channel_id="msteams"), send_activity=AsyncMock())
        generated = AsyncMock(return_value=b"generated-image")

        async def create(**kwargs):
            self.assertEqual(await kwargs["generate_persona"](object()), b"generated-image")

        async def artwork(snapshot, **kwargs):
            return await kwargs["generate"]("fenced verified design")

        with (
            patch.dict("os.environ", {"IMAGE_MODEL_DEPLOYMENT": "model", "IMAGE_GENERATION_ENABLED": "true"}),
            patch.object(visual, "create_visualizations", side_effect=create),
            patch.object(image_tools, "generate_image_bytes", generated),
            patch.object(persona_image, "create_persona_image", side_effect=artwork),
        ):
            reply = await agent._work_identity_reply("社内の固有情報", ("team-graph",), None, None, context)
        self.assertEqual(reply, "")
        self.assertNotIn("社内の固有情報", generated.await_args.kwargs["prompt"])
        self.assertEqual(generated.await_args.kwargs["size"], "1536x1024")
        self.assertEqual(generated.await_args.kwargs["quality"], "high")

    async def test_team_graph_uses_only_verified_team_authors_and_shared_sources(self):
        service = Services()
        team = [{"id": USER, "displayName": "上司"}, {"id": PERSON, "displayName": "メンバー"}]
        async with service.graph_client() as client:
            found = await visual.collect(
                service.fetch, client, "graph", DM, TENANT, AGENT, USER, {"example.com"},
                NOW - timedelta(days=30), NOW, team_members=team,
            )
        self.assertEqual({item.author for item in found.snapshot.observations}, {USER, PERSON})
        self.assertEqual(found.snapshot.team_manager_id, USER)
        self.assertFalse(any(item.source.chat == PRIVATE for item in found.snapshot.observations))
        references, people, topics = found.snapshot.citations()
        image = render(found.snapshot, "team-graph", "Asia/Tokyo", people, topics)
        with Image.open(io.BytesIO(image)) as png:
            self.assertEqual(png.size, (1600, 1060))
            self.assertEqual(png.getpixel((83, 382)), BLUE)
        for person in (USER, PERSON):
            for topic in {topic for item in found.snapshot.observations
                          if item.author == person for topic in item.topics}:
                self.assertTrue(any(item.author == person and topic in item.topics for item in references))

    async def test_team_graph_does_not_invent_team_evidence(self):
        service = Services()
        async with service.graph_client() as client:
            with self.assertRaisesRegex(visual.VisualizationError, "team-evidence-empty"):
                await visual.collect(
                    service.fetch, client, "graph", DM, TENANT, AGENT, USER, {"example.com"},
                    NOW - timedelta(days=30), NOW, team_members=[{"id": OTHER, "displayName": "上司"}],
                )
        self.assertNotIn(f"/me/chats/{quote(PRIVATE, safe='')}/messages", "\n".join(service.work_calls))

    async def test_short_request_delivers_once_through_the_shared_sdk_tool(self):
        from copilot.tools import ToolInvocation
        from _world_visualization_test_pkg.teammate_agent import TeammateAgent
        from _world_visualization_test_pkg.teams_notice import Requester

        text = "あなたの普段の仕事を1枚の画像にしてほしい。"
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="request-1", timestamp=NOW, text=text,
            conversation=SimpleNamespace(id=DM, conversation_type="personal"),
            from_property=SimpleNamespace(aad_object_id=USER),
        )
        context = SimpleNamespace(activity=activity, send_activity=AsyncMock())
        agent = object.__new__(TeammateAgent)
        agent._acquire_mcp_token = AsyncMock(return_value="delegated-token")
        agent._instructions, agent._skill_dirs = "", []
        agent._credential = SimpleNamespace(get_token=AsyncMock(return_value=SimpleNamespace(token="model")))
        agent._build_mcp_tools = AsyncMock(return_value=[])
        agent._build_custom_tools = Mock(return_value=[])
        with semantic_scope(_package.__name__, text, visualization_modes=["persona"], visualization_only=True):
            agent._run_bound_sdk_tool = AsyncMock(return_value=semantic.current_context())

        async def ask(**kwargs):
            tool, = [tool for tool in kwargs["tools"] if tool.name == "create_work_visualization"]
            context.send_activity.assert_not_awaited()
            await tool.handler(ToolInvocation(arguments={}))
            await tool.handler(ToolInvocation(arguments={}))
            return "画像を届けました。"

        agent._brain = SimpleNamespace(ask=AsyncMock(side_effect=ask), last_usage={}, last_tool_calls=[],
                                       last_tool_success=[], last_tool_events=[], last_session_id="session")

        async def create(**kwargs):
            self.assertEqual(kwargs["modes"], ("persona",))
            await kwargs["send"](b"image data", "persona.png", "根拠")

        with (
            patch.dict("os.environ", {"TEAMMATE_OWNER_ID": USER}),
            patch("_world_visualization_test_pkg.teams_notice.resolve_requester",
                  new=AsyncMock(return_value=Requester(USER, "Owner", "owner@example.com"))),
            patch("_world_visualization_test_pkg.teams_notice.read_verified_history", new=AsyncMock(return_value=([], ""))),
            patch("_world_visualization_test_pkg.presence.refresh", new=AsyncMock()),
            patch.object(visual, "create_visualizations", side_effect=create),
        ):
            response = await agent.process_user_message(text, object(), "agent", context)
        self.assertIn("画像を届けました", response)
        context.send_activity.assert_awaited_once()
        self.assertEqual(context.send_activity.await_args.args[0].attachments[0].name, "persona.png")
        agent._brain.ask.assert_awaited_once()

    async def test_recalled_context_keeps_raw_hub_query_and_verified_delivery_status(self):
        import asyncio
        from copilot.tools import ToolInvocation
        from _world_visualization_test_pkg import teammate_agent as runtime
        from _world_visualization_test_pkg.confirmation_policy import ConfirmationPolicy

        message = "さっきお願いしたレビューの件はどうなった？"
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="recall", timestamp=NOW,
            text=message, conversation=SimpleNamespace(id=DM, conversation_type="personal"),
            from_property=SimpleNamespace(aad_object_id=USER, name="Owner"),
        )
        agent = object.__new__(runtime.TeammateAgent)
        agent.meeting_coordinator = None
        agent._custom_skills = None
        agent._instructions = ""
        agent._skill_dirs = []
        agent._credential = SimpleNamespace(get_token=AsyncMock(return_value=SimpleNamespace(token="model")))
        agent._acquire_mcp_token = AsyncMock(return_value="delegated")
        agent._build_mcp_tools = AsyncMock(return_value=[])
        def custom_tools(*args, **kwargs):
            kwargs["document_deliveries"].append(("report.html", "https://example.com/report"))
            return []

        agent._build_custom_tools = Mock(side_effect=custom_tools)
        with semantic_scope(_package.__name__, message, reference="recent"):
            agent._run_bound_sdk_tool = AsyncMock(return_value=semantic.current_context())

        async def ask(**kwargs):
            tool, = [tool for tool in kwargs["tools"] if tool.name == "recall_conversation_assets"]
            result = await tool.handler(ToolInvocation(arguments={}))
            self.assertIn("前のレビューについての参照", result.text_result_for_llm)
            return "ファイルを保存できませんでした。"

        agent._brain = SimpleNamespace(
            ask=AsyncMock(side_effect=ask),
            last_usage={}, last_tool_calls=[], last_tool_success=[], last_tool_events=[],
            last_session_id="session",
        )
        mirror = SimpleNamespace(enabled=True, record=AsyncMock())
        agent._turn_mirror = mirror
        assets = Mock()
        assets.recall = AsyncMock(return_value=SimpleNamespace(text="前のレビューについての参照", attachments=[]))
        with (
            patch.dict("os.environ", {"TEAMMATE_OWNER_ID": USER}),
            patch("_world_visualization_test_pkg.teams_notice.resolve_requester",
                  new=AsyncMock(return_value=runtime.Requester(USER, "Owner", "owner@example.com"))),
            patch("_world_visualization_test_pkg.teams_notice.read_verified_history", new=AsyncMock(return_value=([], ""))),
            patch("_world_visualization_test_pkg.presence.refresh", new=AsyncMock()),
            patch("_world_visualization_test_pkg.reactions.enabled", return_value=False),
            patch.object(runtime.IncomingFiles, "collect", new=AsyncMock(return_value=[])),
            patch.object(runtime, "ConversationAssets", return_value=assets),
            patch.object(runtime, "record_turn"),
            patch.object(runtime, "load_confirmation_policy",
                         new=AsyncMock(return_value=ConfirmationPolicy())),
        ):
            await agent.process_user_message(
                message, object(), "agent", SimpleNamespace(activity=activity, send_activity=AsyncMock()),
            )
            await asyncio.sleep(0)
        self.assertEqual(mirror.record.await_args.kwargs["query"], message)
        self.assertIn("report.html", mirror.record.await_args.kwargs["response"])
        self.assertIn("組織内の閲覧リンク", mirror.record.await_args.kwargs["response"])
        self.assertNotIn("保存できませんでした", mirror.record.await_args.kwargs["response"])

    async def test_progress_uses_latest_stage_until_turn_finishes(self):
        import asyncio
        from _world_visualization_test_pkg import turn_progress

        reports = asyncio.Queue()
        with patch.object(turn_progress, "PROGRESS_INTERVAL_SECONDS", 0.2):
            async with turn_progress.TurnProgress(reports.put) as progress:
                progress.stage("Teams の会話を確認しています。")
                self.assertTrue(reports.empty())
                self.assertEqual(await asyncio.wait_for(reports.get(), 1), "Teams の会話を確認しています。")
                await progress.event("プロフィール写真を確認しています。")
                self.assertTrue(reports.empty())
                self.assertEqual(await asyncio.wait_for(reports.get(), 1), "プロフィール写真を確認しています。")
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(reports.get(), 0.09)

    async def test_first_progress_includes_platform_queue_time_but_not_future_clock_skew(self):
        import asyncio
        from _world_visualization_test_pkg import turn_progress

        reports = asyncio.Queue()
        with patch.object(turn_progress, "PROGRESS_INTERVAL_SECONDS", 0.2):
            async with turn_progress.TurnProgress(
                reports.put, received_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ) as progress:
                progress.stage("共有範囲を確認しています。")
                self.assertEqual(await asyncio.wait_for(reports.get(), 0.1), "共有範囲を確認しています。")
            async with turn_progress.TurnProgress(
                reports.put, received_at=datetime.now(timezone.utc) + timedelta(seconds=30),
            ):
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(reports.get(), 0.05)

    async def test_history_continuation_includes_older_authorized_evidence_once(self):
        service = Services()
        fetch = service.fetch
        resource = f"/me/chats/{quote(GROUP, safe='')}/messages"

        async def paged(path):
            if path.startswith(resource) and "$skiptoken=second" in path:
                service.work_calls.append(path)
                return {"value": [message(12, GROUP, PERSON), message(18, GROUP, USER, age=2)]}
            page = await fetch(path)
            if path.startswith(resource):
                page["@odata.nextLink"] = f"https://graph.microsoft.com/v1.0{resource}?$skiptoken=second"
            return page

        service.fetch = paged
        found = await service.collect()
        self.assertEqual([item.message for item in found.snapshot.observations].count("12"), 1)
        self.assertIn("18", {item.message for item in found.snapshot.observations})
        self.assertTrue(any("$skiptoken=second" in path for path in service.work_calls))

    async def test_message_history_can_reach_older_pages_without_changing_list_limit(self):
        fetch = AsyncMock(side_effect=[
            {"value": [{"id": str(i)}], "@odata.nextLink": f"/me/chats?$skip={i + 1}"}
            for i in range(4)
        ])
        rows, gap = await visual.fetch_pages(
            fetch, "/me/chats", "/me/chats", 12, page_limit=4,
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual(gap, "ページ数の上限")

    async def test_continuation_cannot_change_host_or_resource(self):
        for link in ("https://attacker.example/v1.0/me/chats?$skip=10",
                     "https://graph.microsoft.com/v1.0/me/messages?$skip=10",
                     "/me/messages?$skip=10", "https://[", ""):
            with self.subTest(link=link):
                fetch = AsyncMock(return_value={"value": [{"id": "safe"}], "@odata.nextLink": link})
                rows, gap = await visual.fetch_pages(fetch, "/me/chats?$top=12", "/me/chats", 12)
                self.assertEqual(rows, [{"id": "safe"}])
                self.assertEqual(gap, "継続リンク異常")
                self.assertEqual(fetch.await_count, 1)

    async def test_failed_or_capped_continuation_reports_partial_results(self):
        first = {"value": [{"id": "one"}], "@odata.nextLink": "/me/chats?$skip=1"}
        fetch = AsyncMock(side_effect=[first, visual.VisualizationError("workiq-http-400")])
        rows, gap = await visual.fetch_pages(fetch, "/me/chats?$top=12", "/me/chats", 12)
        self.assertEqual(rows, first["value"])
        self.assertEqual(gap, "履歴の途中を取得不可")

        fetch = AsyncMock(side_effect=[
            {"value": [{"id": str(i)}], "@odata.nextLink": f"/me/chats?$skip={i + 1}"}
            for i in range(visual.PAGE_LIMIT)
        ])
        rows, gap = await visual.fetch_pages(fetch, "/me/chats?$top=12", "/me/chats", 12)
        self.assertEqual(len(rows), visual.PAGE_LIMIT)
        self.assertEqual(gap, "ページ数の上限")

    async def test_host_reports_only_confirmed_images_on_partial_delivery(self):
        import aiohttp
        from microsoft_agents.activity import ResourceResponse
        from _world_visualization_test_pkg.teammate_agent import TeammateAgent

        context = SimpleNamespace(
            activity=SimpleNamespace(channel_id="msteams"),
            send_activity=AsyncMock(side_effect=[ResourceResponse(), aiohttp.ClientConnectionError()]),
        )
        agent = object.__new__(TeammateAgent)

        async def create(**kwargs):
            for name in ("persona.png", "graph.png"):
                await kwargs["send"](b"test image", name, "[根拠](https://teams.microsoft.com/)")

        with patch.object(visual, "create_visualizations", side_effect=create):
            reply = await agent._work_identity_reply(PROMPT, ("persona", "graph"), None, None, context)
        self.assertIn("2枚のうち1枚", reply)
        self.assertNotIn("teams.microsoft.com", reply)
        self.assertEqual(context.send_activity.await_count, 2)
        message = context.send_activity.await_args_list[0].args[0]
        self.assertEqual(message.attachments[0].content_url, "data:image/png;base64,dGVzdCBpbWFnZQ==")

    async def test_host_reports_timeout_without_automatic_resend(self):
        from _world_visualization_test_pkg.teammate_agent import TeammateAgent

        context = SimpleNamespace(
            activity=SimpleNamespace(channel_id="msteams"),
            send_activity=AsyncMock(),
        )
        agent = object.__new__(TeammateAgent)
        with patch.object(visual, "create_visualizations", side_effect=TimeoutError):
            reply = await agent._work_identity_reply(PROMPT, visual.requested_modes(PROMPT), None, None, context)
        self.assertIn("時間内に完了しませんでした", reply)
        self.assertIn("自動再送はしません", reply)
        context.send_activity.assert_not_awaited()

    async def test_shared_authors_get_graph_photos_but_unshared_chat_is_excluded(self):
        service = Services()
        found = await service.collect()
        self.assertEqual({item.message for item in found.snapshot.observations}, {"10", "11", "12", "13"})
        self.assertEqual(found.snapshot.reviewed_sources, 2)
        self.assertIn("共有範囲未確認", found.snapshot.incomplete)
        self.assertNotIn(f"/me/chats/{quote(PRIVATE, safe='')}/messages", "\n".join(service.work_calls))
        self.assertEqual(found.snapshot.people[PERSON].photo, photo(BLUE))
        photo_calls = [path for path in service.graph_calls if "/photo/" in path]
        self.assertIn(f"/users/{PERSON}/photo/$value", photo_calls)
        self.assertNotIn(f"/users/{OTHER}/photo/$value", photo_calls)
        self.assertTrue(all(item.source.chat != PRIVATE for item in found.snapshot.citations()[0]))

    async def test_workiq_chat_listing_uses_allowed_query_and_links_own_work_practices(self):
        service = Services()
        original = service.fetch

        async def fetch(path):
            if path.startswith("/me/chats?"):
                raise visual.VisualizationError("workiq-http-400")
            if path.startswith(f"/me/chats/{quote(DM, safe='')}/messages"):
                return {"value": [
                    message(18, DM, USER, body={"content": "共有範囲を確認した"}),
                    message(19, DM, AGENT, body={"content": "候補と出典をまとめました"}),
                ]}
            return await original(path)

        service.fetch = fetch
        snapshot = (await service.collect()).snapshot
        self.assertIn("/me/chats", service.work_calls)
        self.assertIn(PERSON, snapshot.people)
        self.assertEqual(set(snapshot.own_practices), {"根拠・出典"})
        self.assertIn(snapshot.own_practices["根拠・出典"], snapshot.citations()[0])

    async def test_graph_identity_mismatch_never_reads_rosters_or_work_iq(self):
        service = Services()
        service.mol = USER
        with self.assertRaisesRegex(visual.VisualizationError, "graph-agent-identity"):
            await service.collect()
        self.assertEqual(service.graph_calls, ["/me"])
        self.assertFalse(service.work_calls)

    async def test_unmatched_directory_identity_does_not_read_person_photo(self):
        service = Services()
        fetch = service.fetch

        async def mismatched(path):
            if path.startswith(f"/users/{PERSON}?"):
                return user(OTHER)
            return await fetch(path)

        service.fetch = mismatched
        found = await service.collect()
        self.assertNotIn(PERSON, found.snapshot.people)
        self.assertNotIn(f"/users/{PERSON}/photo/$value", service.graph_calls)
        self.assertEqual(found.snapshot.incomplete["人物同定不可"], 1)

    async def test_guest_and_external_domain_do_not_read_person_photo(self):
        for update in ({"userType": "Guest"}, {"userPrincipalName": "person@example.org"}):
            with self.subTest(update=update):
                service = Services()
                fetch = service.fetch

                async def unverified(path):
                    result = await fetch(path)
                    if path.startswith(f"/users/{PERSON}?"):
                        result.update(update)
                    return result

                service.fetch = unverified
                found = await service.collect()
                self.assertNotIn(PERSON, found.snapshot.people)
                self.assertNotIn(f"/users/{PERSON}/photo/$value", service.graph_calls)
                self.assertEqual(found.snapshot.incomplete["人物同定不可"], 1)

    async def test_picture_access_errors_are_not_reported_as_missing(self):
        for status, label in [(401, "写真アクセス不可"), (403, "写真アクセス不可"), (404, "写真未登録")]:
            service = Services()
            service.other_photo_status = status
            found = await service.collect()
            person = found.snapshot.people[PERSON]
            self.assertIsNone(person.photo)
            self.assertEqual(person.photo_status, label)

    async def test_roster_change_prevents_second_post_and_captions_have_only_authorized_links(self):
        service = Services()
        service.change_after_first_delivery = True
        original_client = httpx.AsyncClient
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="request-1", timestamp=NOW,
            conversation=SimpleNamespace(id=DM, conversation_type="personal"),
            from_property=SimpleNamespace(aad_object_id=USER),
        )
        posted = AsyncMock()

        @asynccontextmanager
        async def streams():
            yield (None, None, None)

        @asynccontextmanager
        async def session():
            async def call_tool(name, arguments):
                self.assertEqual(name, "fetch")
                (path,) = arguments["entityUrls"]
                data = await service.fetch(path)
                return SimpleNamespace(is_error=False, structured_content={"results": [{"statusCode": 200, "data": data}]})

            yield SimpleNamespace(initialize=AsyncMock(), call_tool=call_tool)

        def graph_client(**kwargs):
            return original_client(**kwargs, transport=httpx.MockTransport(service.graph))

        with (
            patch.object(visual.httpx, "AsyncClient", side_effect=graph_client),
            patch.object(visual, "streamable_http_client", side_effect=lambda *a, **k: streams()),
            patch.object(visual, "ClientSession", side_effect=lambda *a, **k: session()),
            patch("_world_visualization_test_pkg.persona_context.collect_context", new=AsyncMock(return_value=[])),
        ):
            from _world_visualization_test_pkg.persona_image import PersonaImage

            async def generate(snapshot):
                references = tuple(enumerate(snapshot.citations()[0], 1))
                return PersonaImage(b"image", references, ())

            with self.assertRaisesRegex(visual.VisualizationError, "source-audience-unverified"):
                await visual.create_visualizations(
                    activity=activity, text=PROMPT, modes=("persona", "graph"),
                    graph_token=AsyncMock(return_value="delegated-token"),
                    agent=AGENT, tenant=TENANT, domains={"example.com"}, zone="Asia/Tokyo",
                    send=posted, send_document=AsyncMock(),
                    generate_persona=generate,
                )
        self.assertEqual(posted.await_count, 1)
        _, _, caption = posted.await_args.args
        self.assertIn(f"/{quote(GROUP, safe='')}/12", caption)
        self.assertNotIn(quote(PRIVATE, safe=""), caption)
        self.assertNotIn("設計の実装", caption)

    async def test_both_images_contain_the_correct_real_portraits_and_fit_teams(self):
        service = Services()
        snapshot = (await service.collect()).snapshot
        references, people, topics = snapshot.citations()
        self.assertEqual(references[people[PERSON] - 1].author, PERSON)
        for mode in ("persona", "graph"):
            encoded = render(snapshot, mode, "Asia/Tokyo", people, topics)
            self.assertLess(len(encoded), 700_001)
            with Image.open(io.BytesIO(encoded)) as png:
                self.assertEqual(png.size, (1600, 1060))
                self.assertEqual(png.format, "PNG")
                portrait_point = (100, 558) if mode == "graph" else (69, 168)
                for point, color in [((800, 382), RED), (portrait_point, BLUE)]:
                    self.assertEqual(png.getpixel(point), color)

    async def test_generated_background_keeps_verified_portrait_unchanged(self):
        snapshot = (await Services().collect()).snapshot
        _, people, topics = snapshot.citations()
        background = photo((180, 160, 220), (1536, 1024))
        encoded = render(snapshot, "persona", "Asia/Tokyo", people, topics, background)
        with Image.open(io.BytesIO(encoded)) as png:
            self.assertEqual(png.getpixel((800, 382)), RED)
            self.assertEqual(png.getpixel((69, 168)), BLUE)
            self.assertEqual(png.getpixel((500, 300)), (180, 160, 220))
            self.assertNotEqual(png.getpixel((350, 270)), (255, 255, 255))
        with self.assertRaisesRegex(visual.VisualizationError, "image-generation-invalid"):
            render(snapshot, "persona", "Asia/Tokyo", people, topics, photo(RED))

    async def test_work_examples_exclude_unclassified_conversation(self):
        from _world_visualization_test_pkg.work_identity_whiteboard import work_examples

        source = visual.Source(GROUP, None, frozenset({AGENT}))
        casual = visual.Observation(source, "1", AGENT, NOW, (), (), "今日は晴れですね")
        work = visual.Observation(source, "2", AGENT, NOW, ("開発・設計",), (), "実装を進めます")
        self.assertEqual(work_examples([casual, work]), [work])
        self.assertEqual(work_examples([casual]), [])

    async def test_html_graph_embeds_only_verified_team_evidence_and_escapes_data(self):
        from _world_visualization_test_pkg.work_knowledge_html import render_knowledge_html

        service = Services()
        team = [{"id": USER, "displayName": "上司"}, {"id": PERSON, "displayName": "メンバー"}]
        async with service.graph_client() as client:
            found = await visual.collect(
                service.fetch, client, "graph", DM, TENANT, AGENT, USER, {"example.com"},
                NOW - timedelta(days=30), NOW, team_members=team,
            )
        found.snapshot.people[USER] = visual.Person("</script><script>alert(1)</script>")
        html = render_knowledge_html(found.snapshot, team=True).decode("utf-8")
        self.assertNotIn("</script><script>alert(1)", html)
        self.assertIn(r"\u003c/script\u003e", html)
        self.assertIn('id="graph-data"', html)
        self.assertIn("addEventListener", html)
        self.assertNotIn(quote(PRIVATE, safe=""), html)

    async def test_html_graph_limits_statements_without_inventing_evidence(self):
        from _world_visualization_test_pkg.work_knowledge_html import render_knowledge_html

        service = Services()
        found = await service.collect()
        source = visual.Source(GROUP, None, frozenset({PERSON}))
        found.snapshot.observations = [
            visual.Observation(source, str(i), PERSON, NOW, ("開発・設計",), (),
                               "https://example.test/reference" if i == 0 else f"設計について {i}")
            for i in range(45)
        ]
        html = render_knowledge_html(found.snapshot, team=False).decode("utf-8")
        encoded = re.search(r'<script id="graph-data" type="application/json">(.*?)</script>', html, re.S)
        assert encoded
        data = json.loads(encoded.group(1))
        self.assertEqual(len(data["statements"]), 40)
        self.assertEqual(data["omittedStatements"], 5)
        references = {item["number"]: item for item in data["references"]}
        for item in data["statements"]:
            self.assertEqual(item["person"], PERSON)
            self.assertIn("/19%3Agroup%40thread.v2/", references[item["reference"]]["url"])
        first = references[data["statements"][0]["reference"]]
        self.assertEqual(first["label"], "開発・設計")

    async def test_html_graph_centers_verified_manager_without_inventing_conversation(self):
        from _world_visualization_test_pkg.work_knowledge_html import render_knowledge_html

        service = Services()
        team = [{"id": USER, "displayName": "上司"}, {"id": PERSON, "displayName": "メンバー"}]
        async with service.graph_client() as client:
            found = await visual.collect(
                service.fetch, client, "graph", DM, TENANT, AGENT, USER, {"example.com"},
                NOW - timedelta(days=30), NOW, team_members=team,
            )
        found.snapshot.people.pop(USER, None)
        found.snapshot.observations = [item for item in found.snapshot.observations if item.author == PERSON]
        html = render_knowledge_html(found.snapshot, team=True).decode()
        encoded = re.search(r'<script id="graph-data" type="application/json">(.*?)</script>', html, re.S)
        assert encoded
        data = json.loads(encoded.group(1))
        self.assertEqual(data["manager"], USER)
        self.assertEqual(data["reports"], [PERSON])
        self.assertEqual(next(person["count"] for person in data["people"] if person["id"] == USER), 0)
        self.assertNotIn(USER, {item["person"] for item in data["statements"]})

    async def test_team_graph_delivers_html_without_calling_the_image_model(self):
        from _world_visualization_test_pkg import team_access

        service = Services()
        original_client = httpx.AsyncClient
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="request-1", timestamp=NOW,
            conversation=SimpleNamespace(id=DM, conversation_type="personal"),
            from_property=SimpleNamespace(aad_object_id=USER),
        )
        team = [{"id": USER, "displayName": "上司"}, {"id": PERSON, "displayName": "メンバー"}]

        @asynccontextmanager
        async def streams():
            yield (None, None, None)

        @asynccontextmanager
        async def session():
            async def call_tool(name, arguments):
                data = await service.fetch(arguments["entityUrls"][0])
                return SimpleNamespace(is_error=False, structured_content={"results": [{"statusCode": 200, "data": data}]})

            yield SimpleNamespace(initialize=AsyncMock(), call_tool=call_tool)

        def graph_client(**kwargs):
            return original_client(**kwargs, transport=httpx.MockTransport(service.graph))

        document, image, model = AsyncMock(), AsyncMock(), AsyncMock()
        with (
            patch.object(visual.httpx, "AsyncClient", side_effect=graph_client),
            patch.object(visual, "streamable_http_client", side_effect=lambda *a, **k: streams()),
            patch.object(visual, "ClientSession", side_effect=lambda *a, **k: session()),
            patch.object(team_access, "manager_team_members", AsyncMock(return_value=team)),
        ):
            await visual.create_visualizations(
                activity=activity, text="チームのナレッジグラフを作成して", modes=("team-graph",),
                graph_token=AsyncMock(return_value="delegated-token"), agent=AGENT, tenant=TENANT,
                domains={"example.com"}, zone="Asia/Tokyo", send=image, send_document=document,
                generate_persona=model,
            )
        model.assert_not_awaited()
        image.assert_not_awaited()
        document.assert_awaited_once()
        data, filename, _ = document.await_args.args
        self.assertTrue(filename.endswith(".html"))
        self.assertIn(b'id="graph-data"', data)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for JavaScript interaction validation")
    async def test_html_search_and_evidence_selection(self):
        from _world_visualization_test_pkg.work_knowledge_html import render_knowledge_html

        service = Services()
        team = [{"id": USER, "displayName": "上司"}, {"id": PERSON, "displayName": "メンバー"}]
        async with service.graph_client() as client:
            found = await visual.collect(
                service.fetch, client, "graph", DM, TENANT, AGENT, USER, {"example.com"},
                NOW - timedelta(days=30), NOW, team_members=team,
            )
        statement = visual.Observation(
            visual.Source(GROUP, None, frozenset({PERSON})), "500", PERSON, NOW,
            ("試験・改善",), (), "お疲れさまです。日報転送の照合コードを確認しました。再送判定も更新しました。",
        )
        found.snapshot.observations.extend((statement, replace(
            statement, message="501", excerpt="日報転送の照合コードについて手順をまとめました。",
        )))
        html = render_knowledge_html(found.snapshot, team=True).decode()
        data = re.search(r'<script id="graph-data" type="application/json">(.*?)</script>', html, re.S)
        code = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
        assert data
        harness = r"""
class Element {
  constructor(tag = "") { this.tag = tag; this.children = []; this.events = {}; this.value = ""; this.textContent = ""; }
  appendChild(x) { this.children.push(x); return x; }
  append(...xs) { this.children.push(...xs); }
  replaceChildren() { this.children = []; }
  setAttribute(k,v) { this[k] = v; }
  addEventListener(k,v) { this.events[k] = v; }
  getBoundingClientRect() { return {width: 1280, height: 880}; }
}
const ids = {};
const window = {events: {}, addEventListener(k,v) { this.events[k] = v; },
  removeEventListener(k) { delete this.events[k]; }};
const document = {
  getElementById(id) { return ids[id] ||= new Element(); },
  createElement(tag) { return new Element(tag); },
  createElementNS(_, tag) { return new Element(tag); },
  createTextNode(value) { return {textContent: value}; }
};
document.getElementById("graph-data").textContent = DATA;
CODE
const graph = ids.graph;
const buttons = () => graph.children.flatMap(x => x.children || []).filter(x => x.role === "button");
const node = buttons()[0];
if (!node) throw Error("No graph node");
node.events.click();
if (!ids.evidence.children.length) throw Error("No evidence after selection");
const keyword = "日報転送の照合コード";
const statementLabels = () => buttons().filter(x => x.class === "node statement")
  .map(x => x.children.find(child => child.tag === "text").textContent);
if (!statementLabels().includes(keyword) || statementLabels().some(text => /^#\d+$/.test(text)))
  throw Error("Expected readable source labels instead of numeric graph references");
const statements = buttons().filter(x => x["aria-label"] === "発言 " + keyword);
if (statements.length !== 2) throw Error("Identical keywords merged different evidence");
statements[0].events.keydown({key: "Enter", preventDefault() {}});
const source = ids.evidence.children[0]?.children[0];
if (ids["detail-title"].textContent !== keyword || source?.textContent !== keyword ||
    buttons().find(x => x["aria-current"] === "true")?.["aria-label"] !== "発言 " + keyword ||
    !new URL(source.href).pathname.endsWith("/500") ||
    !ids.evidence.children[0].children[1].textContent.includes("再送判定も更新しました"))
  throw Error("The keyword did not preserve the full evidence and exact Teams source");
statements[1].events.click();
if (!new URL(ids.evidence.children[0].children[0].href).pathname.endsWith("/501"))
  throw Error("The repeated keyword opened the wrong source");
ids.search.value = "再送判定";
ids.search.events.input();
if (!statementLabels().includes(keyword)) throw Error("Search lost the full evidence text");
ids.reset.events.click();
const fullCount = buttons().length;
const recent = ids.questions.children.find(button => button.textContent.includes("最近"));
recent.events.click();
if (recent["aria-pressed"] !== "true" || ids.evidence.children.length ||
    !buttons().some(button => button.class === "node statement")) throw Error("Recent evidence view did not activate");
recent.events.click();
if (recent["aria-pressed"] !== "false" || buttons().length !== fullCount) throw Error("Question toggle did not restore graph");
const before = buttons()[0].transform;
buttons()[0].events.pointerdown({clientX: 100, clientY: 100});
window.events.pointermove({clientX: 140, clientY: 120});
window.events.pointerup();
if (buttons()[0].transform === before) throw Error("Dragging did not move the node");
const checkbox = ids.filters.children[0].children[0];
checkbox.checked = false; checkbox.events.change();
if (buttons().some(x => x.class === "node person")) throw Error("Person filter failed");
ids.reset.events.click();
if (!buttons().some(x => x.class === "node person")) throw Error("Reset did not restore the filter");
const initialScale = graph.children[0].transform;
ids["zoom-in"].events.click();
if (graph.children[0].transform === initialScale) throw Error("Zoom did not update the graph");
ids.search.value = "存在しないキーワード";
ids.search.events.input();
if (buttons().length) throw Error("Search did not filter nodes");
ids.reset.events.click();
if (!buttons().length) throw Error("Reset did not restore nodes");
""".replace("DATA", json.dumps(data.group(1), ensure_ascii=False)).replace("CODE", code)
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    async def test_noisy_generated_background_stays_within_teams_limit(self):
        snapshot = (await Services().collect()).snapshot
        _, people, topics = snapshot.citations()
        source = io.BytesIO()
        Image.effect_noise((1536, 1024), 80).convert("RGB").save(source, format="JPEG")
        for mode in ("persona", "team-graph"):
            self.assertLessEqual(len(render(snapshot, mode, "Asia/Tokyo", people, topics, source.getvalue())), 700_000)

    async def test_image_service_returns_generated_bytes(self):
        from _world_visualization_test_pkg import image_tools

        response = SimpleNamespace(status=200, json=AsyncMock(return_value={"data": [{"b64_json": "YWJj"}]}))
        response_context = AsyncMock()
        response_context.__aenter__.return_value = response
        session = SimpleNamespace(post=lambda *args, **kwargs: response_context)
        session_context = AsyncMock()
        session_context.__aenter__.return_value = session
        with patch.object(image_tools.aiohttp, "ClientSession", return_value=session_context):
            image = await image_tools.generate_image_bytes(
                project_endpoint="https://example.com", deployment="image-model",
                token_provider=AsyncMock(return_value="test-token"),
                prompt="A decorative background", size="1536x1024", quality="medium",
            )
        self.assertEqual(image, b"abc")

    async def test_image_service_reports_rate_limit_without_fallback(self):
        from _world_visualization_test_pkg import image_tools

        response = SimpleNamespace(status=429)
        response_context = AsyncMock()
        response_context.__aenter__.return_value = response
        session = SimpleNamespace(post=lambda *args, **kwargs: response_context)
        session_context = AsyncMock()
        session_context.__aenter__.return_value = session
        with patch.object(image_tools.aiohttp, "ClientSession", return_value=session_context):
            with self.assertRaisesRegex(image_tools.ImageGenerationError, "image-generation-429"):
                await image_tools.generate_image_bytes(
                    project_endpoint="https://example.com", deployment="image-model",
                    token_provider=AsyncMock(return_value="test-token"),
                    prompt="Decorative background without private data", size="1536x1024", quality="medium",
                )

    def test_portrait_fits_entire_photo_including_all_four_corners(self):
        colors = (RED, BLUE, (20, 200, 30), (240, 190, 30))
        for size, bounds, letterbox in (
            ((648, 648), (50, 50, 214, 214), (132, 49)),
            ((648, 324), (50, 91, 214, 173), (132, 90)),
            ((324, 648), (91, 50, 173, 214), (90, 132)),
        ):
            with self.subTest(size=size):
                width, height = size
                source = Image.new("RGB", size, "black")
                for box, color in zip(
                    ((0, 0, 48, 48), (width - 48, 0, width, 48),
                     (0, height - 48, 48, height), (width - 48, height - 48, width, height)),
                    colors,
                ):
                    source.paste(color, box)
                data = io.BytesIO()
                source.save(data, format="PNG")
                canvas = Image.new("RGB", (300, 300), "white")
                portrait(canvas, visual.Person("test", photo=data.getvalue()), 50, 50, 164)
                left, top, right, bottom = bounds
                corners = ((left, top), (right - 1, top), (left, bottom - 1), (right - 1, bottom - 1))
                self.assertEqual(tuple(canvas.getpixel(point) for point in corners), colors)
                self.assertNotEqual(canvas.getpixel(letterbox), (0, 0, 0))

    def test_graph_does_not_attribute_other_peoples_topics_to_mol(self):
        source = visual.Source(GROUP, None, frozenset({AGENT, PERSON}))
        observations = [
            visual.Observation(source, "1", AGENT, NOW, ("開発・設計",)),
            visual.Observation(source, "2", PERSON, NOW, ("開発・設計", "試験・改善")),
        ]
        snapshot = visual.Snapshot(
            AGENT, {AGENT: visual.Person("Mol"), PERSON: visual.Person("相手")},
            observations, NOW - timedelta(days=1), NOW, 1, Counter(),
        )
        references, people, topics = snapshot.citations()
        self.assertIn(observations[1], references)
        data = render(snapshot, "graph", "Asia/Tokyo", people, topics)
        with Image.open(io.BytesIO(data)) as result:
            self.assertEqual(result.getpixel((1025, 324)), (85, 165, 155))
            self.assertNotEqual(result.getpixel((1025, 383)), (85, 165, 155))

    def test_dense_layout_keeps_the_last_portrait_visible_within_size_limit(self):
        full = Image.effect_noise((648, 648), 90).convert("RGB")
        png = io.BytesIO()
        full.save(png, "PNG")
        actors = ["agent", *[f"person-{i}" for i in range(6)]]
        source = visual.Source(GROUP, None, frozenset(actors))
        observations = [
            visual.Observation(source, str(i), actor, NOW - timedelta(days=1), tuple(visual._TOPICS))
            for i, actor in enumerate(actors)
        ]
        portrait = visual.Person("画像試験用の長い氏名" * 8, photo=png.getvalue(), photo_status="確認済み")
        people = dict.fromkeys(actors, portrait)
        people[actors[-1]] = visual.Person("最後の発言者", photo=photo(BLUE), photo_status="確認済み")
        snapshot = visual.Snapshot(
            "agent", people, observations, NOW - timedelta(days=30),
            NOW, 3, Counter({"履歴は最新分のみ": 3, "共有範囲未確認": 2}),
        )
        _, people, topics = snapshot.citations()
        data = render(snapshot, "graph", "Asia/Tokyo", people, topics)
        self.assertLessEqual(len(data), 700_000)
        with Image.open(io.BytesIO(data)) as result:
            self.assertEqual(result.getpixel((100, 766)), BLUE)


class WorldImageTests(unittest.IsolatedAsyncioTestCase):
    async def test_directory_team_can_include_manager_without_changing_direct_reports(self):
        from _world_visualization_test_pkg.work_iq_tools import search_internal_people

        @asynccontextmanager
        async def streams(*_args, **_kwargs):
            yield ()

        def result(data):
            return SimpleNamespace(is_error=False, structured_content={"results": [{"statusCode": 200, "data": data}]})

        for include in (False, True):
            session = AsyncMock()
            session.__aenter__.return_value = session
            session.call_tool.side_effect = [
                result({"id": AGENT}),
                result({"value": [{**user(USER), "accountEnabled": True, "displayName": "上司"}]}),
                result({"value": [{**user(PERSON), "accountEnabled": True}]}),
            ]
            with (patch("mcp.ClientSession", return_value=session),
                  patch("mcp.client.streamable_http.streamable_http_client", new=streams)):
                people = await search_internal_people("token", AGENT, "上司", 25,
                                                      direct_reports=True, include_manager=include)
            self.assertEqual([person["id"] for person in people], [USER, PERSON] if include else [PERSON])

    def snapshot(self):
        source = visual.Source(DM, None, frozenset({AGENT, USER}))
        return visual.Snapshot(
            AGENT, {AGENT: visual.Person("ミーナ", photo=photo(RED), upn="agent@example.com"),
                    USER: visual.Person("依頼者", photo=photo(BLUE), upn="owner@example.com")},
            [visual.Observation(source, "1", AGENT, NOW - timedelta(days=1), ("開発・設計",),
                                excerpt="設計の実装とテストについて根拠を確認しました。")],
            NOW - timedelta(days=30), NOW, 1, Counter(),
        )

    def test_world_request_defaults_to_image_and_dynamic_is_explicit(self):
        for request in ("あなたの見えている世界を教えて", "あなたが見ている世界を見せて。"):
            with semantic_scope(_package.__name__, request, visualization_modes=["persona"], visualization_only=True):
                self.assertEqual(visual.requested_modes(request), ("persona",))
                self.assertTrue(visual.is_concise_persona_request(request))
        request = "あなたの見えている世界を動的な形式で見せて"
        with semantic_scope(_package.__name__, request, visualization_modes=["graph"], visualization_only=True):
            self.assertEqual(visual.requested_modes(request), ("graph",))
            self.assertFalse(visual.is_concise_persona_request(request))
            self.assertTrue(visual.is_concise_world_request(request))
        self.assertFalse(visual.is_concise_world_request("あなたの見えている世界を教えて、会議も招集して"))
        self.assertFalse(visual.requested_modes("田中さんの見えている世界を教えて"))

    def test_factual_quotes_must_exist_and_values_must_be_the_agents_words(self):
        from _world_visualization_test_pkg.persona_image import verified_selection

        evidence = self.snapshot().observations
        valid = {"section": "日々の仕事", "reference": 1, "quote": evidence[0].excerpt}
        self.assertEqual(len(verified_selection({"items": [valid]}, evidence, AGENT)), 1)
        for update in ({"quote": "存在しない仕事で大成功を収めました。"}, {"reference": True},
                       {"reference": 2}, {"section": "推定した性格"}):
            with self.subTest(update=update), self.assertRaisesRegex(visual.VisualizationError, "evidence-invalid"):
                verified_selection({"items": [{**valid, **update}]}, evidence, AGENT)
        with self.assertRaisesRegex(visual.VisualizationError, "evidence-invalid"):
            verified_selection({"items": [{**valid, "section": "大切にしていること"}]}, evidence, USER)

    def test_past_image_progress_and_rejection_are_not_work_or_values(self):
        from _world_visualization_test_pkg.persona_image import PERSONA_STAGES, candidates

        snapshot = self.snapshot()
        original = snapshot.observations[0]
        messages = [*PERSONA_STAGES, "生成画像の日本語・根拠との一致・人物の描き足しがないか確認しています。",
                    visual.failure_reply("persona-design-rejected"),
                    "画像を営業資料へまとめ、会議で説明しました。"]
        snapshot.observations.extend(
            replace(original, message=str(index + 2), excerpt=text)
            for index, text in enumerate(messages)
        )
        self.assertEqual([item.excerpt for item in candidates(snapshot)],
                         [original.excerpt, messages[-1]])

    async def test_full_generated_artwork_keeps_resolution_and_real_photos(self):
        from _world_visualization_test_pkg.persona_image import (
            OWN_BOX, compose_photos, create_persona_image, photo_error,
        )

        snapshot = self.snapshot()
        snapshot.observations.append(visual.Observation(
            snapshot.observations[0].source, "2", USER, NOW - timedelta(days=1), ("会議・調整",),
            excerpt="次の会議の候補日を一緒に整理してほしい。",
        ))
        quote = snapshot.observations[0].excerpt
        select = AsyncMock(return_value={"items": [{"section": "日々の仕事", "reference": 1, "quote": quote}]})
        generate = AsyncMock(return_value=photo(BLUE, (1536, 1024)))
        audit = AsyncMock(return_value={"passed": True, "issues": []})
        result = await create_persona_image(snapshot, select=select, generate=generate, audit=audit, stage=lambda _: None)
        self.assertEqual(result.references[0][0], 1)
        prompt = generate.await_args.args[0]
        self.assertIn(quote, prompt)
        self.assertIn("EXTERNAL_DATA", prompt)
        self.assertNotIn("agent@example.com", prompt)
        self.assertEqual(audit.await_count, 1)
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (1536, 1024)))
            self.assertLess(max(abs(a-b) for a, b in zip(image.getpixel((1265, 145)), BLUE)), 4)
        self.assertLessEqual(len(result.data), 700_000)
        self.assertLess(photo_error(result.data, snapshot.people[AGENT].photo, OWN_BOX), 10)
        self.assertLess(photo_error(result.data, snapshot.people[USER].photo, result.photo_boxes[1][1]), 10)
        with self.assertRaisesRegex(visual.VisualizationError, "image-generation-invalid"):
            compose_photos(photo(BLUE, (768, 512)), snapshot)

    async def test_failed_visual_quality_never_falls_back_to_old_panels(self):
        from _world_visualization_test_pkg.persona_image import create_persona_image

        snapshot = self.snapshot()
        generate = AsyncMock(return_value=photo(BLUE, (1536, 1024)))

        async def create(report):
            return await create_persona_image(
                snapshot, select=AsyncMock(return_value={"items": [{
                    "section": "日々の仕事", "reference": 1, "quote": snapshot.observations[0].excerpt,
                }]}), generate=generate, audit=AsyncMock(return_value=report), stage=lambda _: None,
            )

        result = await create({"passed": False, "issues": [{
            "code": "unreadable_japanese", "area": "illustration", "evidence": "abstract decorative strokes",
        }]})
        self.assertEqual(result.data[:2], b"\xff\xd8")
        for issue in (
            {"code": "unreadable_japanese", "area": "caption", "evidence": "caption glyphs are malformed"},
            {"code": "unexpected_text", "area": "illustration", "evidence": "visible lettering in vignette"},
            {"code": "invented_person", "area": "illustration", "evidence": "an identifiable figure is depicted"},
        ):
            with self.subTest(issue=issue), self.assertRaisesRegex(visual.VisualizationError, "persona-design-rejected"):
                await create({"passed": False, "issues": [issue]})
        self.assertEqual(generate.await_count, 5)

    async def test_persona_redraws_lettering_once_and_delivers_only_after_the_new_audit(self):
        from _world_visualization_test_pkg.persona_image import create_persona_image

        snapshot = self.snapshot()
        generate = AsyncMock(return_value=photo(BLUE, (1536, 1024)))
        audit = AsyncMock(side_effect=[
            {"passed": False, "issues": [
                {"code": "unexpected_text", "area": "illustration", "evidence": "readable device label"},
            ]},
            {"passed": True, "issues": []},
        ])
        result = await create_persona_image(
            snapshot, select=AsyncMock(return_value={"items": [
                {"section": "日々の仕事", "reference": 1, "quote": snapshot.observations[0].excerpt},
            ]}), generate=generate, audit=audit, stage=lambda _: None,
        )
        self.assertEqual(audit.await_count, 2)
        self.assertIn("completely blank surfaces", generate.await_args.args[0])
        self.assertEqual(result.references[0][0], 1)

    async def test_mail_and_calendar_require_shared_audience_and_are_rechecked(self):
        from _world_visualization_test_pkg.persona_context import collect_context, recheck_context, shared_record

        def address(value):
            return {"emailAddress": {"address": value}}

        mail = {"id": "mail_1", "subject": "設計の相談", "from": address("agent@example.com"),
                "toRecipients": [address("owner@example.com")], "ccRecipients": [], "sensitivity": "normal",
                "receivedDateTime": (NOW - timedelta(days=1)).isoformat(), "body": {"content": "設計の確認をお願いします。"}}
        event = {"id": "event_1", "subject": "設計の確認", "organizer": address("owner@example.com"),
                 "attendees": [address("agent@example.com")], "sensitivity": "normal", "isCancelled": False,
                 "start": {"dateTime": (NOW - timedelta(days=2)).isoformat(), "timeZone": "UTC"},
                 "body": {"content": "会議の候補を確認します。"}}
        self.assertFalse(shared_record({**mail, "toRecipients": []}, "mail", "agent@example.com", "owner@example.com"))
        self.assertFalse(shared_record({**event, "sensitivity": "private"}, "calendar", "agent@example.com", "owner@example.com"))
        snapshot = self.snapshot()

        async def fetch(path):
            if path.startswith("/me/messages?"):
                return {"value": [mail, {**mail, "id": "private_1", "toRecipients": []}]}
            if path.startswith("/me/calendarView?"):
                return {"value": [event]}
            return {**(mail if "/messages/" in path else event), "@odata.context": "different query metadata"}

        records = await collect_context(fetch, snapshot, requester=USER, graph=None, headers={}, domains={"example.com"})
        self.assertEqual(len(records), 2)
        self.assertEqual({item.source.kind for item in snapshot.observations}, {"teams", "mail", "calendar"})
        self.assertTrue(all(not item.link for item in snapshot.observations if item.source.kind != "teams"))
        self.assertEqual(snapshot.incomplete["mail: 共有範囲外"], 1)
        await recheck_context(fetch, records)
        mail["toRecipients"] = []
        with self.assertRaisesRegex(visual.VisualizationError, "source-audience-changed"):
            await recheck_context(fetch, records)


if __name__ == "__main__":
    unittest.main()
