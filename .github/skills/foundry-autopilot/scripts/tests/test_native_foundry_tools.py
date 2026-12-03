"""Verify that native tools do not claim success without results."""

import asyncio
import base64
import unittest
from pathlib import Path
from types import ModuleType
import sys
from unittest.mock import AsyncMock, Mock

PACKAGE = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
overlay = ModuleType("native_tool_overlay")
overlay.__path__ = [str(PACKAGE)]
sys.modules[overlay.__name__] = overlay
from native_tool_overlay.native_foundry_tools import (  # noqa: E402
    check_html, completed_output, file_citation, publication_sources,
)
from native_tool_overlay.file_delivery import grant_requester_read  # noqa: E402
from native_tool_overlay.teams_notice import notice_text, post_notice  # noqa: E402


class NativeToolEvidenceTests(unittest.TestCase):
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
        me.json.return_value = {"id": "agent", "identityParentId": "instance"}
        chat = Mock()
        chat.json.return_value = {"chatType": "oneOnOne"}
        members = Mock()
        members.json.return_value = {"value": [{"userId": "owner"}, {"userId": "agent"}]}
        sent = Mock(status_code=201)
        sent.json.return_value = {"id": "notification"}
        client = Mock(get=AsyncMock(side_effect=[me, chat, members]), post=AsyncMock(return_value=sent))
        asyncio.run(post_notice(client, "test-token", "chat", "owner", "", "notice"))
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
