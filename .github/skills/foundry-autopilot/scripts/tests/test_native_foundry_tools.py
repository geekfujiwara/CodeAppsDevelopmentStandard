"""Verify that native tools do not claim success without results."""

import asyncio
import base64
import json
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
import sys
from unittest.mock import AsyncMock, Mock, patch

PACKAGE = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
overlay = ModuleType("native_tool_overlay")
overlay.__path__ = [str(PACKAGE)]
sys.modules[overlay.__name__] = overlay
from native_tool_overlay.native_foundry_tools import (  # noqa: E402
    check_html, completed_output, file_citation, publication_sources,
)
from native_tool_overlay.file_delivery import grant_requester_read  # noqa: E402
from native_tool_overlay.teams_notice import notice_text, post_notice  # noqa: E402
from native_tool_overlay import calendar_availability as calendar  # noqa: E402
from native_tool_overlay.copilot_brain import (  # noqa: E402
    mcp_servers_from_responses_tools, responses_mcp_tool, work_iq_ask_verified,
)
from native_tool_overlay import work_iq_tools as work_iq  # noqa: E402


class NativeToolEvidenceTests(unittest.TestCase):
    def test_work_iq_denial_does_not_disable_the_graph_fallback(self):
        self.assertFalse(work_iq_ask_verified("workiq-ask", {
            "isError": True, "structuredContent": {"error": "Access denied by WorkIQ policy."},
        }))
        self.assertFalse(work_iq_ask_verified("workiq-ask", "AADSTS65001 consent required"))
        complete = "09:00 is free and 13:00 is busy."
        self.assertTrue(work_iq_ask_verified(
            "workiq-ask", complete, {"question": "Check 09:00-09:30 and 13:00-13:30."}
        ))
        self.assertFalse(work_iq_ask_verified(
            "workiq-ask", "09:00 is free; 13:00 is 未確認.",
            {"question": "Check 09:00-09:30 and 13:00-13:30."},
        ))
        self.assertFalse(work_iq_ask_verified("calendar-ask", "free"))

    def test_work_iq_server_is_token_gated_and_honors_an_explicit_allowlist(self):
        server = {
            "mcpServerName": "workiq",
            "url": "https://workiq.svc.cloud.microsoft/mcp",
            "tokenScope": "api://workiq.svc.cloud.microsoft/.default",
            "allowedTools": ["ask"],
            "requiresToken": True,
        }
        self.assertIsNone(responses_mcp_tool(server, None))
        tool, = [responses_mcp_tool(server, "agent-token")]
        self.assertEqual(tool["allowed_tools"], ["ask"])
        converted = mcp_servers_from_responses_tools([tool])
        self.assertEqual(converted["workiq"]["tools"], ["ask"])
        self.assertEqual(converted["workiq"]["headers"], {"Authorization": "Bearer agent-token"})

    def test_scaffold_exposes_the_complete_work_iq_catalog(self):
        import json

        manifest = json.loads((PACKAGE / "ToolingManifest.json").read_text(encoding="utf-8"))
        work_iq, = [server for server in manifest["mcpServers"] if server["mcpServerName"] == "workiq"]
        expected = {
            "ask", "call_function", "create_entity", "delete_entity", "discover", "do_action",
            "fetch", "fetch_blob", "get_schema", "list_agents", "retrieve", "search_paths", "update_entity",
        }
        self.assertEqual(set(work_iq["allowedTools"]), expected)
        self.assertTrue(work_iq["requiresToken"])

    def test_work_iq_get_schedule_strips_event_details_and_fallback_reasons_are_safe(self):
        payload = {
            "value": [{
                "scheduleId": "owner@example.com", "availabilityView": "0200",
                "scheduleItems": [{"subject": "private", "location": "private"}],
            }],
        }
        self.assertEqual(calendar.schedule_payload(payload, "owner@example.com", 4), "0200")
        payload["value"][0]["error"] = {"message": "private"}
        with self.assertRaisesRegex(ValueError, "did not return availability"):
            calendar.schedule_payload(payload, "owner@example.com", 4)
        self.assertEqual(calendar.work_iq_fallback_reason(ValueError("workiq-policy-denied")),
                         "workiq-policy-denied")
        self.assertEqual(calendar.work_iq_fallback_reason(ValueError("private PII and spaces")),
                         "workiq-invalid-result")
        self.assertEqual(
            calendar.work_iq_fallback_reason(BaseExceptionGroup("mcp", [RuntimeError("transport")])),
            "workiq-transport",
        )
        self.assertEqual(
            calendar.work_iq_fallback_reason(BaseExceptionGroup(
                "mcp", [RuntimeError("transport"), ValueError("workiq-policy-denied")]
            )),
            "workiq-policy-denied",
        )

    def test_calendar_checks_the_hired_agent_and_exposes_only_the_matching_free_busy_view(self):
        params = calendar.AvailabilityParams(address="owner@example.com", start="2026-03-03T09:00:00+09:00",
                                             end="2026-03-03T10:00:00+09:00")
        me, chat, members = (Mock(), Mock(), Mock())
        me.json.return_value = {"id": "agent", "identityParentId": "instance"}
        chat.json.return_value = {"chatType": "oneOnOne"}
        members.json.return_value = {"value": [{"userId": "agent"}, {"userId": "owner"}]}
        row = {"scheduleId": "owner@example.com", "availabilityView": "02",
               "scheduleItems": [{"subject": "private-event", "isPrivate": True}]}
        response = Mock()
        response.json.return_value = {"value": [row]}
        client = Mock(get=AsyncMock(side_effect=[me, chat, members]), post=AsyncMock(return_value=response))
        value = asyncio.run(calendar.read_availability(client, "agent-token", "chat", "owner", "",
                                                       {"example.com"}, params))
        self.assertEqual(json.loads(value), {
            "start": "2026-03-03T00:00:00+00:00", "end": "2026-03-03T01:00:00+00:00",
            "intervalMinutes": 30, "availabilityView": "02",
        })
        self.assertTrue(client.post.await_args.args[0].endswith("/me/calendar/getSchedule"))
        row["error"] = {"responseCode": "ErrorAccessDenied"}
        client.get.side_effect = [me, chat, members]
        with self.assertRaisesRegex(ValueError, "did not return availability"):
            asyncio.run(calendar.read_availability(client, "agent-token", "chat", "owner", "agent",
                                                  {"example.com"}, params))
        client.post.reset_mock()
        me.json.return_value = {"id": "owner"}
        client.get.side_effect = [me]
        with self.assertRaisesRegex(ValueError, "hired agent user's"):
            asyncio.run(calendar.read_availability(client, "owner-token", "chat", "owner", "agent",
                                                  {"example.com"}, params))
        client.post.assert_not_awaited()

    def test_calendar_rejects_an_external_or_multi_address_query_before_graph(self):
        client = Mock(get=AsyncMock(), post=AsyncMock())
        for address in ("someone@example.org", "other@example.com,owner@example.com"):
            params = calendar.AvailabilityParams(address=address, start="2026-03-03T00:00:00Z",
                                                 end="2026-03-03T01:00:00Z")
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, "internal domain"):
                asyncio.run(calendar.read_availability(client, "token", "chat", "owner", "agent",
                                                      {"example.com"}, params))
        client.get.assert_not_awaited()
        client.post.assert_not_awaited()

    def test_work_iq_rejects_the_wrong_delegated_user_before_calling_ask(self):
        response = {
            "structuredContent": {"results": [{"statusCode": 200, "data": {"id": "someone-else"}}]},
        }
        with patch.object(work_iq, "call_tool", new=AsyncMock(return_value=response)) as call:
            with self.assertRaisesRegex(work_iq.WorkIQFailure, "does not match"):
                asyncio.run(work_iq.require_requester(Mock(), "endpoint", {}, "requester"))
        self.assertEqual(call.await_args.args[-2:], ("fetch", {"entityUrls": ["/me?$select=id"]}))

    def test_work_iq_does_not_substitute_a_managed_identity_when_teams_context_is_missing(self):
        context = SimpleNamespace(activity=SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"), conversation=SimpleNamespace(id="chat"),
            type="message", channel_id="msteams", id="message", text="Work IQ Ask",
        ))
        graph, token = AsyncMock(), AsyncMock()
        with patch.object(work_iq, "define_tool", side_effect=lambda name, **kwargs: kwargs["handler"]):
            with work_iq.work_iq_gateway_call(None):
                ask, _ = work_iq.build_work_iq_tools(
                    context=context, endpoint="endpoint", owner="owner", zone="Asia/Tokyo",
                    graph_token=graph, foundry_token=token,
                )
            result = asyncio.run(ask(work_iq.AskParams(), None))
        self.assertEqual(result.error, "no-caller-context")
        graph.assert_not_awaited()
        token.assert_not_awaited()

    def test_work_iq_pins_the_toolbox_to_the_same_https_project(self):
        project = "https://example.services.ai.azure.com/api/projects/example"
        url = work_iq.runtime_toolbox_url(project, "colleague", "2")
        self.assertEqual(url, project + "/toolboxes/colleague-work-iq-runtime/versions/2/mcp?api-version=v1")
        with self.assertRaisesRegex(ValueError, "current Foundry project"):
            work_iq.runtime_toolbox_url("https://example.com/api/projects/example", "colleague", "2")
    def test_text_without_completed_tool_call_is_not_search_evidence(self):
        response = {"output": [{"type": "web_search_call", "status": "in_progress"},
                               {"type": "message", "content": [{"type": "output_text", "text": "A result"}]}]}
        with self.assertRaisesRegex(ValueError, "did not complete"):
            completed_output(response, "web_search_call")

    def test_web_sources_must_be_https_citations_not_links_in_free_text(self):
        with self.assertRaisesRegex(ValueError, "no verifiable"):
            publication_sources([{"text": "Look at https://example.com"}])
        citation = {"type": "url_citation", "url": "https://example.com/news", "title": "News"}
        self.assertEqual(publication_sources([{"annotations": [citation, citation]}]),
                         {"https://example.com/news": "News"})

    def test_download_is_bound_to_the_exact_requested_artifact(self):
        info = {"type": "container_file_citation", "filename": "test.html", "container_id": "c", "file_id": "f"}
        self.assertEqual(file_citation([{"annotations": [info]}], "test.html"), ("c", "f"))
        with self.assertRaisesRegex(ValueError, "exact requested"):
            file_citation([{"annotations": [info]}], "other.html")

    def test_active_html_does_not_get_delivered(self):
        check_html(b"<html><body><h1>Test</h1></body></html>")
        for data in (b"<html><script>1</script></html>", b"<html><img onerror='x'></html>", b"not html"):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "static document"):
                check_html(data)

    def test_grant_binds_exactly_the_requester_to_the_updated_read_only_link(self):
        url = "https://example.sharepoint.com/old"
        updated = "https://example.sharepoint.com/new"
        permission = {"roles": ["read"], "link": {"scope": "users", "type": "view", "webUrl": updated},
                      "grantedToIdentities": [{"user": {"id": "requester"}}]}
        response = Mock(status_code=200)
        response.json.return_value = {"value": [{"id": "specific-people-permission", "link": {"scope": "users"}}]}
        verification = Mock()
        verification.json.return_value = permission
        client = Mock(post=AsyncMock(return_value=response), get=AsyncMock(return_value=verification))
        self.assertEqual(asyncio.run(grant_requester_read(client, {}, "new-file", url, "requester")), updated)
        share_id = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        self.assertTrue(client.post.call_args.args[0].endswith(f"/shares/{share_id}/permission/grant"))
        self.assertEqual(client.post.call_args.kwargs["json"], {
            "recipients": [{"objectId": "requester"}], "roles": ["read"],
        })
        self.assertTrue(client.get.call_args.args[0].endswith("/me/drive/items/new-file/permissions/specific-people-permission"))
        permission["grantedToIdentities"].append({"user": {"id": "other"}})
        with self.assertRaisesRegex(ValueError, "exactly the authenticated requester"):
            asyncio.run(grant_requester_read(client, {}, "new-file", url, "requester"))

    def test_notice_uses_only_an_explicit_quoted_post_command(self):
        self.assertEqual(notice_text("依頼します。\n別投稿：「承認済みの通知」"), "承認済みの通知")
        for invalid in ("別投稿はせず「通知」を返信してください", "別投稿：通知", "別投稿：「通知」\n送らないで"):
            self.assertIsNone(notice_text(invalid))

    def test_notice_cannot_post_with_another_identity_or_to_an_unrelated_chat(self):
        me = Mock()
        me.json.return_value = {"id": "agent"}
        chat = Mock()
        chat.json.return_value = {"chatType": "oneOnOne"}
        members = Mock()
        members.json.return_value = {"value": [{"userId": "owner"}, {"userId": "agent"}]}
        sent = Mock(status_code=201)
        sent.json.return_value = {"id": "notification"}
        client = Mock(get=AsyncMock(side_effect=[me, chat, members]), post=AsyncMock(return_value=sent))
        asyncio.run(post_notice(client, "test-token", "chat", "owner", "agent", "notice"))
        client.post.assert_awaited_once()
        self.assertEqual(client.post.call_args.kwargs["json"], {"body": {"contentType": "text", "content": "notice"}})
        client.post.reset_mock()
        members.json.return_value["value"][0]["userId"] = "unrelated"
        client.get.side_effect = [me, chat, members]
        with self.assertRaisesRegex(ValueError, "verified existing developer/agent chat"):
            asyncio.run(post_notice(client, "test-token", "chat", "owner", "agent", "notice"))
        client.post.assert_not_awaited()
        me.json.return_value = {"id": "owner"}
        client.get.side_effect = [me]
        with self.assertRaisesRegex(ValueError, "hired agent user's delegated token"):
            asyncio.run(post_notice(client, "test-token", "chat", "owner", "agent", "notice"))
        client.post.assert_not_awaited()
