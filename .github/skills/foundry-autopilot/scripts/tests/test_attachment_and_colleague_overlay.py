"""Regression tests for colleague 1:1 messaging, URL stripping, and local attachment reading/handover."""

import importlib.util
import json
import sys
import tempfile
import types
import unittest
import uuid
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from overlay_fixtures import semantic_scope

OVERLAY_PKG = (
    Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
)

AGENT = str(uuid.UUID(int=1))
REQUESTER_ID = str(uuid.UUID(int=2))
COLLEAGUE_ID = str(uuid.UUID(int=3))
TENANT = str(uuid.UUID(int=4))


def _load_overlay_package() -> str:
    pkg_name = "_test_autopilot_pkg_colleague"
    if pkg_name in sys.modules:
        return pkg_name
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(OVERLAY_PKG)]
    sys.modules[pkg_name] = pkg
    for mod in (
        "reactions",
        "teams_notice",
        "outbound_formatting",
        "untrusted_content",
        "incoming_files",
        "conversation_assets",
        "file_delivery",
        "calendar_availability",
        "calendar_writes",
        "meeting_graph",
        "work_iq_tools",
        "attachment_tools",
        "skill_sync",
        "confirmation_policy",
        "general_conversation",
        "private_transport",
        "schedules",
        "owner_sharing",
    ):
        spec = importlib.util.spec_from_file_location(f"{pkg_name}.{mod}", OVERLAY_PKG / f"{mod}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[f"{pkg_name}.{mod}"] = module
        spec.loader.exec_module(module)
    return pkg_name


class ColleagueMessagingAndAttachmentTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pkg = _load_overlay_package()
        cls.uc = sys.modules[f"{cls.pkg}.untrusted_content"]
        cls.fmt = sys.modules[f"{cls.pkg}.outbound_formatting"]
        cls.att = sys.modules[f"{cls.pkg}.attachment_tools"]
        cls.notice = sys.modules[f"{cls.pkg}.teams_notice"]

    def test_natural_reply_and_short_ok_pass_guard_while_negations_are_blocked(self) -> None:
        chat_args = {"parentUrl": f"/chats/19%3A{AGENT}_{COLLEAGUE_ID}%40unq.gbl.spaces/messages"}
        for msg in (
            "あなたとAlexさんの1vs1のチャット。それに返信して。",
            "Ok",
            "OKです。送ってください。",
            "お願いします！",
            "いいよ、そのまま送って",
        ):
            with semantic_scope(self.pkg, msg):
                for tool, args in (("workiq-create_entity", chat_args), ("send_colleague_teams_message", {})):
                    self.assertIsNone(self.uc.guard_work_iq_write(
                        tool, args, message=msg, channel="msteams", semantic_authorized=True,
                    ))

        for refused in ("送信しないでください", "返信していいですか？", "送らないで", "試してくれる？"):
            self.assertIsNotNone(self.uc.guard_work_iq_write("workiq-create_entity", chat_args, message=refused, channel="msteams"))
            self.assertIsNotNone(self.uc.guard_work_iq_write("send_colleague_teams_message", {}, message=refused, channel="msteams"))

        self.assertIsNotNone(
            self.uc.guard_work_iq_write("send_colleague_teams_message", {}, message="OK 送って", channel="agents:email")
        )

    def test_strip_inaccessible_teams_links(self) -> None:
        third_party_dm = f"https://teams.microsoft.com/l/message/19%3A{AGENT}_{COLLEAGUE_ID}%40unq.gbl.spaces/100"
        own_dm = f"https://teams.microsoft.com/l/message/19%3A{AGENT}_{REQUESTER_ID}%40unq.gbl.spaces/200"
        group_id = "19:teamgroup@thread.v2"
        group_url = "https://teams.microsoft.com/l/message/19%3Ateamgroup%40thread.v2/300"

        raw = f"[1件投稿しました]({third_party_dm}) / [自分]({own_dm}) / [グループ]({group_url})"
        cleaned = self.fmt.strip_inaccessible_teams_links(
            raw, requester_id=REQUESTER_ID, current_chat_id=group_id
        )
        self.assertNotIn(third_party_dm, cleaned)
        self.assertIn("1件投稿しました", cleaned)
        self.assertIn(own_dm, cleaned)
        self.assertIn(group_url, cleaned)

    async def test_read_attached_files_and_handover_to_existing_1on1_chat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            incoming = tmp_path / "incoming" / "t1"
            incoming.mkdir(parents=True)
            md_file = incoming / "gear_spec.md"
            md_file.write_text("# 仕様\n変速比: 5.087\n", encoding="utf-8")
            svg_file = incoming / "gear_drawing.svg"
            svg_file.write_text(
                '<svg width="400" height="300" xmlns="http://www.w3.org/2000/svg">'
                "<title>断面図</title><text>バックラッシ 0.12mm</text></svg>",
                encoding="utf-8",
            )
            docx_buf = BytesIO()
            with zipfile.ZipFile(docx_buf, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body><w:p><w:r><w:t>設計メモ</w:t></w:r></w:p></w:body></w:document>",
                )
            docx_file = incoming / "memo.docx"
            docx_file.write_bytes(docx_buf.getvalue())

            outside = tmp_path / "outside.txt"
            outside.write_text("denied", encoding="utf-8")

            posted: list[str] = []

            def graph_mock(request: httpx.Request) -> httpx.Response:
                path = request.url.path
                if path == "/v1.0/me":
                    return httpx.Response(200, json={"id": AGENT})
                if path == "/v1.0/me/chats":
                    return httpx.Response(200, json={"value": [{
                        "id": "existing-colleague-dm",
                        "chatType": "oneOnOne",
                        "members": [{"userId": AGENT}, {"userId": COLLEAGUE_ID}],
                    }]})
                if path in {"/v1.0/chats/requester-dm", "/v1.0/chats/existing-colleague-dm"}:
                    return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "chatType": "oneOnOne"})
                if path == "/v1.0/chats/requester-dm/members":
                    return httpx.Response(200, json={"value": [
                        {"userId": AGENT, "tenantId": TENANT, "roles": ["owner"]},
                        {"userId": REQUESTER_ID, "tenantId": TENANT, "roles": ["owner"]},
                    ]})
                if path == "/v1.0/chats/existing-colleague-dm/members":
                    return httpx.Response(200, json={"value": [
                        {"userId": AGENT, "tenantId": TENANT, "roles": ["owner"]},
                        {"userId": COLLEAGUE_ID, "tenantId": TENANT, "roles": ["owner"]},
                    ]})
                if request.method == "PUT" and "/me/drive/root:/" in path:
                    return httpx.Response(201, json={"id": "up-1", "name": "gear_spec.md"})
                if request.method == "POST" and path == "/v1.0/me/drive/items/up-1/createLink":
                    return httpx.Response(200, json={"link": {
                        "scope": "users", "type": "view", "webUrl": "https://contoso-my.sharepoint.com/:u:/g/personal/agent/link1",
                    }})
                if request.method == "POST" and path.endswith("/permission/grant"):
                    return httpx.Response(200, json={"value": [{
                        "id": "p-1", "roles": ["read"],
                        "link": {"scope": "users", "webUrl": "https://contoso-my.sharepoint.com/:u:/g/personal/agent/link1"},
                    }]})
                if request.method == "GET" and path == "/v1.0/me/drive/items/up-1/permissions/p-1":
                    return httpx.Response(200, json={
                        "id": "p-1", "roles": ["read"],
                        "link": {"scope": "users", "webUrl": "https://contoso-my.sharepoint.com/:u:/g/personal/agent/link1"},
                        "grantedToIdentitiesV2": [{"user": {"id": REQUESTER_ID}}, {"user": {"id": COLLEAGUE_ID}}],
                    })
                raise AssertionError(f"Unexpected Graph request: {request.method} {path}")

            async def fake_token(scope: str) -> str:
                return "workiq-tok" if "workiq" in scope else "graph-tok"

            async def fake_work_iq_entity(_self, _tool, _path_key, path, body, _expected):
                self.assertEqual(path, "/chats/existing-colleague-dm/messages")
                posted.append(body["body"]["content"])
                return {"id": "msg-1", "from": {"user": {"id": AGENT}}}

            real_client = httpx.AsyncClient
            with (
                patch.dict("os.environ", {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}),
                patch.object(self.att, "search_internal_people", new=AsyncMock(return_value=[{
                    "id": COLLEAGUE_ID, "displayName": "Jordan Taylor",
                    "mail": "user@example.com", "userPrincipalName": "user@example.com",
                }])),
                patch.object(self.att.MeetingGraph, "work_iq_entity", new=fake_work_iq_entity),
                patch.object(
                    self.att.httpx, "AsyncClient",
                    side_effect=lambda **_kw: real_client(transport=httpx.MockTransport(graph_mock)),
                ),
            ):
                tools = self.att.build_attachment_and_colleague_tools(
                    activity=SimpleNamespace(conversation=SimpleNamespace(id="requester-dm")),
                    graph_token=fake_token,
                    requester=self.notice.Requester(REQUESTER_ID, "Alex Rivera", "admin@example.com"),
                    agent_id=AGENT,
                    tenant_id=TENANT,
                    current_files=[md_file, svg_file, docx_file],
                )
                by_name = {t.name: t for t in tools}
                r_md = await by_name["read_attached_file"].handler(SimpleNamespace(arguments={"path": "gear_spec.md"}))
                self.assertIn("5.087", r_md.text_result_for_llm)
                r_svg = await by_name["read_attached_file"].handler(SimpleNamespace(arguments={"path": str(svg_file)}))
                self.assertIn("0.12mm", r_svg.text_result_for_llm)
                r_docx = await by_name["read_attached_file"].handler(SimpleNamespace(arguments={"path": "memo.docx"}))
                self.assertIn("設計メモ", r_docx.text_result_for_llm)
                r_bad = await by_name["read_attached_file"].handler(SimpleNamespace(arguments={"path": str(outside)}))
                self.assertEqual(r_bad.result_type, "failure")

                r_send = await by_name["send_colleague_teams_message"].handler(SimpleNamespace(arguments={
                    "recipient": "Jordan Taylor",
                    "message": "Jordanさん、こんにちは！🚗\n\n設計レビューをお願いします✨",
                    "attachment_paths": ["gear_spec.md", "gear_drawing.svg"],
                }))
                self.assertIn("Jordan Taylor", r_send.text_result_for_llm)
                self.assertNotIn("teams.microsoft.com/l/", r_send.text_result_for_llm)
                self.assertEqual(len(posted), 1)
                self.assertIn("gear_spec.md", posted[0])
                with patch.object(
                    self.att.MeetingGraph, "work_iq_entity",
                    new=AsyncMock(side_effect=self.att.CalendarWriteBlocked("workiq-http-405", "unsupported")),
                ):
                    failed = await by_name["send_colleague_teams_message"].handler(SimpleNamespace(arguments={
                        "recipient": "Jordan Taylor", "message": "日報をお願いします。",
                    }))
                self.assertEqual(failed.result_type, "failure")
                self.assertEqual(len(posted), 1)

    async def test_confirmation_policy_skill_and_natural_owner_sharing_without_commands(self) -> None:
        cp = sys.modules[f"{self.pkg}.confirmation_policy"]
        os_mod = sys.modules[f"{self.pkg}.owner_sharing"]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            agent_skills_dir = OVERLAY_PKG.parent / "agent-skills"
            loaded = await cp.load_confirmation_policy(None, [agent_skills_dir], home=tmp_path)
            self.assertEqual(loaded.autonomy_mode, "plan-once")
            self.assertIn("共有してもいいですか？よかったらOKとか良いよって言ってくださいね", loaded.share_confirmation_phrase)

            await cp.save_confirmation_policy(
                cp.UpdateConfirmationSkillParams(autonomy_mode="autonomous"),
                store=None,
                home=tmp_path,
            )
            reloaded = await cp.load_confirmation_policy(None, [agent_skills_dir], home=tmp_path)
            self.assertEqual(reloaded.autonomy_mode, "autonomous")

        url = "https://contoso-my.sharepoint.com/personal/u/Documents/a.md"
        request = f"この資料見たいんだけど共有してもらえるかな？ {url}"
        with semantic_scope(self.pkg, request, share_kind="url", share_url=url, share_instruction=request):
            extracted = os_mod.extract_natural_share_request(request, os_mod.expand_document_hosts("contoso.sharepoint.com"))
        self.assertEqual(
            extracted,
            ("url", "https://contoso-my.sharepoint.com/personal/u/Documents/a.md", ""),
        )
        with semantic_scope(self.pkg, "いいよ！", share_decision="approve", share_instruction="いいよ！"):
            self.assertEqual(os_mod.parse_natural_share_decision("いいよ！"), (True, ""))
        with semantic_scope(self.pkg, "今回は見送りで", share_decision="deny", share_instruction="今回は見送りで"):
            self.assertEqual(os_mod.parse_natural_share_decision("今回は見送りで"), (False, ""))

    async def test_general_conversation_memory_isolation_and_web_search(self) -> None:
        gc = sys.modules[f"{self.pkg}.general_conversation"]
        self.assertTrue(gc.can_use_public_web_search("品川だよ", model_provider="azure"))
        self.assertFalse(
            gc.can_use_public_web_search("https://contoso.sharepoint.com/sites/a/b.docx", model_provider="azure")
        )

        calls = []

        async def ask(instructions, message, history, use_web):
            calls.append((instructions, message, history, use_web))
            return (
                "おはよう☺️ どこの天気が知りたい？駅名や市区町村名を教えてね！"
                if not history
                else "今日（12/13）の品川は曇りのち雨、最高13℃の予報だよ☁️☂️"
            )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            a1 = await gc.run_general_conversation(
                ask=ask, model_provider="azure", display_name="Mol",
                message="おはよう☺️今日の天気は？", reason="outside", zone_name="Asia/Tokyo",
                current_time="2026-12-13 (Sun) 06:34", conversation_id="19:c1", caller_id=COLLEAGUE_ID, home=tmp_path,
            )
            self.assertIn("どこの天気が知りたい", a1)
            a2 = await gc.run_general_conversation(
                ask=ask, model_provider="azure", display_name="Mol",
                message="品川だよ", reason="outside", zone_name="Asia/Tokyo",
                current_time="2026-12-13 (Sun) 06:35", conversation_id="19:c1", caller_id=COLLEAGUE_ID, home=tmp_path,
            )
            self.assertIn("品川", a2)
            self.assertEqual(len(calls[1][2]), 2)
            self.assertEqual(calls[1][1], "品川だよ")
            self.assertTrue(calls[1][3])
            self.assertEqual(gc.latest_general_assistant_reply("19:c1", REQUESTER_ID, home=tmp_path), "")


if __name__ == "__main__":
    unittest.main()
