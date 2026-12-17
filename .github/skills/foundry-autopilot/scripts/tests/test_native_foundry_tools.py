"""Verify that native tools do not claim success without results."""

import asyncio
import ast
import base64
import hashlib
import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
import sys
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from overlay_fixtures import semantic_scope

PACKAGE = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
overlay = ModuleType("native_tool_overlay")
overlay.__path__ = [str(PACKAGE)]
sys.modules[overlay.__name__] = overlay
from native_tool_overlay.native_foundry_tools import (  # noqa: E402
    build_native_tools, build_presentation, check_html, completed_output,
    file_citation, publication_sources,
)
from native_tool_overlay.file_delivery import grant_requester_read  # noqa: E402
from native_tool_overlay import file_delivery  # noqa: E402
from native_tool_overlay import native_foundry_tools as native  # noqa: E402
from native_tool_overlay.teams_notice import notice_text, post_notice  # noqa: E402
from native_tool_overlay import calendar_availability as calendar  # noqa: E402
from native_tool_overlay import calendar_writes  # noqa: E402
from native_tool_overlay import mail_writes  # noqa: E402
from native_tool_overlay.conversation_assets import ConversationAssets  # noqa: E402
from native_tool_overlay.incoming_files import IncomingFile  # noqa: E402
from native_tool_overlay import feedback_intake as feedback  # noqa: E402
from native_tool_overlay.dataverse import Dataverse  # noqa: E402
from native_tool_overlay.copilot_brain import (  # noqa: E402
    CopilotBrain, mcp_servers_from_responses_tools, responses_mcp_tool, work_iq_ask_verified,
)
from native_tool_overlay import work_iq_tools as work_iq  # noqa: E402
from native_tool_overlay.semantic_intent import current_context  # noqa: E402

TEST_ID = str(UUID(int=1))


class NativeToolEvidenceTests(unittest.TestCase):
    def test_approved_mail_rejection_cannot_trigger_another_send(self):
        context = SimpleNamespace(activity=SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"),
            conversation=SimpleNamespace(id="chat"),
            type="message",
            channel_id="msteams",
            id="message",
            text="accept-12345678901234567890123456789012-internal-mail",
        ))

        async def token(scope):
            return "workiq-token" if scope == mail_writes.WORK_IQ_SCOPE else "graph-token"

        send = AsyncMock(side_effect=mail_writes.WorkIQMailPolicyRejected("workiq-http-403", "denied"))
        with (
            patch.object(mail_writes, "work_iq_send", send),
            patch.object(
                mail_writes,
                "verify_private_agent_chat",
                new=AsyncMock(),
            ),
            patch.object(mail_writes.httpx, "AsyncClient") as graph,
            patch.object(
                mail_writes,
                "define_tool",
                side_effect=lambda _name, **kwargs: kwargs["handler"],
            ),
        ):
            handler, _reader = mail_writes.build_mail_write_tools(
                activity=context.activity,
                graph_token=token,
                owner="owner",
                agent="agent",
                internal_domains="example.com",
                owner_address="owner@example.com",
                version="50",
            )
            result = asyncio.run(handler(
                mail_writes.SendEmailParams(
                    recipient="requester",
                    subject="subject",
                    body="body",
                ),
                None,
            ))
            self.assertEqual(result.error, "workiq-http-403")
            duplicate = asyncio.run(handler(
                mail_writes.SendEmailParams(subject="subject", body="body"), None,
            ))
            self.assertEqual(duplicate.error, "duplicate-mail-attempt")
            send.assert_awaited_once()
            graph.assert_called_once()
            graph.return_value.__aenter__.return_value.post.assert_not_awaited()

    def test_ambiguous_work_iq_mail_never_falls_back_or_retries(self):
        context = SimpleNamespace(activity=SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"),
            conversation=SimpleNamespace(id="chat"),
            type="message",
            channel_id="msteams",
            id="message",
            text="accept-12345678901234567890123456789012-internal-mail",
        ))

        async def token(scope):
            return "workiq-token" if scope == mail_writes.WORK_IQ_SCOPE else "graph-token"

        with (
            patch.object(
                mail_writes,
                "work_iq_send",
                new=AsyncMock(side_effect=mail_writes.WorkIQMailOutcomeUnknown(
                    "workiq-indeterminate-send", "unknown"
                )),
            ),
            patch.object(
                mail_writes,
                "verify_private_agent_chat",
                new=AsyncMock(),
            ),
            patch.object(mail_writes.httpx, "AsyncClient") as graph,
            patch.object(
                mail_writes,
                "define_tool",
                side_effect=lambda _name, **kwargs: kwargs["handler"],
            ),
        ):
            handler, _reader = mail_writes.build_mail_write_tools(
                activity=context.activity,
                graph_token=token,
                owner="owner",
                agent="agent",
                internal_domains="example.com",
                owner_address="owner@example.com",
                version="50",
            )
            result = asyncio.run(handler(
                mail_writes.SendEmailParams(
                    recipient="requester",
                    subject="subject",
                    body="body",
                ),
                None,
            ))
        self.assertEqual(result.error, "workiq-indeterminate-send")
        graph.assert_called_once()
        graph.return_value.__aenter__.return_value.post.assert_not_awaited()

    def test_raw_work_iq_sendmail_is_routed_to_the_recovery_tool(self):
        self.assertEqual(
            mail_writes.mail_recovery_tool(
                "do_action", {"actionUrl": "/me/sendMail"}
            ),
            mail_writes.SEND_TOOL,
        )
        self.assertIsNone(
            mail_writes.mail_recovery_tool(
                "do_action", {"actionUrl": "/me/events"}
            )
        )
        self.assertEqual(
            mail_writes.mail_recovery_tool(
                "fetch", {
                    "entityUrls": [
                        "/me/mailFolders/SentItems/messages?$top=2"
                    ]
                },
            ),
            mail_writes.READ_TOOL,
        )

    def test_exact_sent_mail_reader_verifies_subject_and_body_fragment(self):
        context = SimpleNamespace(activity=SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"),
            conversation=SimpleNamespace(id="chat"),
            type="message",
            channel_id="msteams",
            id="message",
            text="accept-12345678901234567890123456789012-mail-retrieve",
        ))

        async def token(_scope):
            return "token"

        row = {
            "subject": "exact subject",
            "body": {"content": "prefix exact-canary suffix"},
            "internetMessageId": "message-id",
        }
        with (
            patch.object(
                mail_writes,
                "work_iq_read_sent",
                new=AsyncMock(return_value=[row]),
            ),
            patch.object(
                mail_writes,
                "verify_private_agent_chat",
                new=AsyncMock(),
            ),
            patch.object(
                mail_writes,
                "define_tool",
                side_effect=lambda _name, **kwargs: kwargs["handler"],
            ),
        ):
            _sender, reader = mail_writes.build_mail_write_tools(
                activity=context.activity,
                graph_token=token,
                owner="owner",
                agent="agent",
                internal_domains="example.com",
                owner_address="owner@example.com",
                version="50",
            )
            result = json.loads(asyncio.run(reader(
                mail_writes.ReadSentEmailParams(
                    subject="exact subject",
                    body_contains="exact-canary",
                ),
                None,
            )))
        self.assertEqual(result["internetMessageId"], "message-id")
        self.assertIn("exact-canary", result["body"])

    def test_file_delivery_preserves_prior_same_name_drive_items(self):
        uploaded = Mock()
        uploaded.raise_for_status.return_value = None
        uploaded.json.return_value = {"id": "item"}
        linked = Mock()
        linked.raise_for_status.return_value = None
        linked.json.return_value = {
            "link": {
                "scope": "organization",
                "type": "view",
                "webUrl": "https://example.sharepoint.com/org",
            }
        }
        client = Mock(
            put=AsyncMock(return_value=uploaded),
            post=AsyncMock(return_value=linked),
        )
        asyncio.run(file_delivery.save_and_link(
            client, {}, "new.pptx", b"pptx", requester="requester", scope="organization",
        ))
        self.assertIn(
            "conflictBehavior=rename",
            client.put.await_args.args[0],
        )
        self.assertNotIn(
            "conflictBehavior=replace",
            client.put.await_args.args[0],
        )
        self.assertEqual(client.post.await_args.kwargs["json"], {"scope": "organization", "type": "view"})
        client.post.assert_awaited_once()

    def test_document_delivery_remembers_the_url_as_an_agent_authored_asset(self):
        tree = ast.parse(
            (PACKAGE / "teammate_agent.py").read_text(encoding="utf-8")
        )
        helper, = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "remember_document_url"
        ]
        calls = [
            node for node in ast.walk(helper)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "remember_url"
        ]
        self.assertEqual(len(calls), 1)
        actor, = [
            keyword for keyword in calls[0].keywords
            if keyword.arg == "actor"
        ]
        self.assertIsInstance(actor.value, ast.Constant)
        self.assertEqual(actor.value.value, "agent")

    def test_deliver_file_uses_organization_scope_for_interactive_documents(self):
        source = Path(tempfile.gettempdir()) / "accepted-output.txt"
        source.write_text("accepted", encoding="utf-8")
        self.addCleanup(source.unlink, missing_ok=True)

        async def token(_scope):
            return "owner-token"

        with (
            patch.object(file_delivery, "resolve_deliverable", return_value=source),
            patch.object(file_delivery, "define_tool", side_effect=(
                lambda _name, **kwargs: kwargs["handler"]
            )),
            patch.object(file_delivery, "save_and_link", new=AsyncMock(
                return_value=({"name": source.name}, "https://example.com/link")
            )) as saved,
            patch.object(file_delivery.httpx, "AsyncClient") as async_client,
        ):
            async_client.return_value.__aenter__ = AsyncMock(
                return_value=Mock()
            )
            async_client.return_value.__aexit__ = AsyncMock(return_value=False)
            handler = file_delivery.build_delivery_tool(
                graph_token=token, requester="owner-object-id"
            )
            asyncio.run(handler(
                file_delivery.DeliverFileParams(path=str(source)), None
            ))
        self.assertEqual(saved.await_args.kwargs["requester"], "owner-object-id")
        self.assertEqual(saved.await_args.kwargs["scope"], "organization")

    def test_stored_file_link_shares_the_existing_file_without_acl_read_or_upload(self):
        import httpx

        requests = []
        def respond(request):
            requests.append(request)
            if request.url.path == "/v1.0/me/drive":
                return httpx.Response(200, json={"id": "agent-drive"})
            if request.method == "GET":
                return httpx.Response(200, json={"value": [{
                    "id": "existing", "name": "news.pptx", "file": {"mimeType": "application/pptx"},
                    "parentReference": {"driveId": "agent-drive"},
                }]})
            return httpx.Response(200, json={"link": {
                "scope": "organization", "type": "view",
                "webUrl": "https://example.sharepoint.com/org",
            }})
        factory = httpx.AsyncClient
        with (
            patch.object(file_delivery.httpx, "AsyncClient", side_effect=lambda **kw: factory(
                **kw, transport=httpx.MockTransport(respond),
            )),
            patch.object(file_delivery, "define_tool", side_effect=lambda _name, **kw: kw["handler"]),
        ):
            handler = file_delivery.build_stored_file_link_tool(graph_token=AsyncMock(return_value="token"))
            result = asyncio.run(handler(file_delivery.StoredFileLinkParams(filename="news.pptx"), None))
        self.assertIn("not a requester-only link", result)
        self.assertEqual([r.method for r in requests], ["GET", "GET", "POST"])
        self.assertTrue(requests[-1].url.path.endswith("/items/existing/createLink"))
        self.assertEqual(json.loads(requests[-1].content), {"scope": "organization", "type": "view"})
        self.assertFalse(any("/permissions" in r.url.path for r in requests))

    def test_stored_file_link_rejects_ambiguous_remote_or_foreign_drive_items(self):
        import httpx

        item = {"id": "file", "name": "news.pptx", "file": {"mimeType": "application/pptx"},
                "parentReference": {"driveId": "own"}}
        cases = [
            {"value": [item, item]},
            {"value": [item], "@odata.nextLink": "next"},
            {"value": [{**item, "remoteItem": {"id": "remote"}}]},
            {"value": [{**item, "parentReference": {"driveId": "other"}}]},
        ]
        factory = httpx.AsyncClient
        for payload in cases:
            with self.subTest(payload=payload):
                requests = []
                def respond(request):
                    requests.append(request)
                    return httpx.Response(200, json={"id": "own"} if request.url.path.endswith("/me/drive") else payload)
                with (
                    patch.object(file_delivery.httpx, "AsyncClient", side_effect=lambda **kw: factory(
                        **kw, transport=httpx.MockTransport(respond),
                    )),
                    patch.object(file_delivery, "define_tool", side_effect=lambda _name, **kw: kw["handler"]),
                ):
                    handler = file_delivery.build_stored_file_link_tool(graph_token=AsyncMock(return_value="token"))
                    result = asyncio.run(handler(file_delivery.StoredFileLinkParams(filename="news.pptx"), None))
                self.assertEqual(result.result_type, "failure")
                self.assertTrue(all(r.method == "GET" for r in requests))

    def test_organization_link_rejects_wrong_scope_edit_links_and_denial_without_retry(self):
        import httpx

        for status, link in [
            (200, {"scope": "anonymous", "type": "view", "webUrl": "https://example.com/link"}),
            (200, {"scope": "organization", "type": "edit", "webUrl": "https://example.com/link"}),
            (403, {}),
        ]:
            with self.subTest(status=status, link=link):
                requests = []
                def respond(request):
                    requests.append(request)
                    return httpx.Response(status, json={"link": link})
                async def run():
                    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                        await file_delivery.create_read_link(client, {}, "existing", "organization")
                with self.assertRaises((ValueError, httpx.HTTPStatusError)):
                    asyncio.run(run())
                self.assertEqual(len(requests), 1)

    def test_delivery_refuses_unverified_additional_recipients_before_any_write(self):
        token = AsyncMock(return_value="agent-token")
        with (
            patch.object(file_delivery, "define_tool", side_effect=lambda _name, **kwargs: kwargs["handler"]),
            patch.object(file_delivery, "save_and_link", new_callable=AsyncMock) as saved,
        ):
            handler = file_delivery.build_delivery_tool(graph_token=token, requester="owner-object-id")
            result = asyncio.run(handler(file_delivery.DeliverFileParams(
                path="untrusted-path", share_with=["recipient@example.com"],
            ), None))
        self.assertEqual(result.error, "recipient-approval-unavailable")
        self.assertEqual(result.result_type, "failure")
        token.assert_not_awaited()
        saved.assert_not_awaited()

    def test_powerpoint_document_is_downloaded_from_code_interpreter_before_delivery(self):
        from pptx import Presentation
        from pptx.util import Inches

        with tempfile.TemporaryDirectory() as temporary:
            pptx_path = Path(temporary) / "news.pptx"
            deck = Presentation()
            for index in range(4):
                slide = deck.slides.add_slide(deck.slide_layouts[5])
                slide.shapes.add_textbox(
                    Inches(1), Inches(1), Inches(6), Inches(1)
                ).text_frame.text = f"News {index + 1}"
                slide.notes_slide.notes_text_frame.text = f"Source {index + 1}"
            deck.save(pptx_path)
            pptx_data = pptx_path.read_bytes()

        toolbox = AsyncMock(return_value=[{"structured_content": {"container_file_citations": [{
            "filename": "news.pptx", "container_id": "container", "file_id": "file",
        }]}}])
        generated = Mock(content=pptx_data)
        generated.raise_for_status.return_value = None
        client = Mock(get=AsyncMock(return_value=generated))
        context = Mock()
        context.__aenter__ = AsyncMock(return_value=client)
        context.__aexit__ = AsyncMock(return_value=False)

        def tool(name, **kwargs):
            return SimpleNamespace(name=name, handler=kwargs["handler"])

        async def token_provider():
            return "model-token"

        async def graph_token(_scope):
            return "owner-token"

        delivered = AsyncMock()
        saved = AsyncMock(return_value=(
            {"name": "news.pptx"},
            "https://example.sharepoint.com/specific-link",
        ))
        with (
            patch.object(native, "define_tool", side_effect=tool),
            patch.object(native.httpx, "AsyncClient", return_value=context),
            patch.object(native, "save_and_link", new=saved),
        ):
            tools = build_native_tools(
                endpoint="https://example.services.ai.azure.com/api/projects/example",
                model_token=token_provider,
                graph_token=graph_token,
                requester="owner-id",
                on_document=delivered,
                toolbox_run=toolbox,
            )
            create = next(
                item for item in tools
                if item.name == "create_powerpoint_document"
            )
            result = asyncio.run(create.handler(
                native.PresentationDocumentParams(
                    filename="news.pptx",
                    brief="Four sourced news slides and notes.",
                    slides=4,
                    speaker_notes=True,
                ),
                None,
            ))

        self.assertIn("Saved the validated PowerPoint", result)
        self.assertEqual(toolbox.await_args.args[0], "code_interpreter")
        self.assertEqual(toolbox.await_args.args[2], "news.pptx")
        self.assertIn('output_files to exactly ["/mnt/data/news.pptx"]', toolbox.await_args.args[1])
        self.assertEqual(
            client.get.await_args.args[0],
            "https://example.services.ai.azure.com/api/projects/example/openai/v1/containers/container/files/file/content",
        )
        self.assertEqual(saved.await_args.args[2], "news.pptx")
        self.assertEqual(saved.await_args.args[3], pptx_data)
        self.assertEqual(saved.await_args.kwargs["requester"], "owner-id")
        delivered.assert_awaited_once_with(
            "news.pptx", "https://example.sharepoint.com/specific-link"
        )

    def test_toolbox_citation_rejects_missing_or_ambiguous_files(self):
        citation = {"filename": "report.html", "container_id": "container", "file_id": "file"}
        results = [{"structured_content": {"container_file_citations": [citation]}}]
        self.assertEqual(native.toolbox_file_citation(results, "report.html"), ("container", "file"))
        with self.assertRaises(ValueError):
            native.toolbox_file_citation(results, "other.html")
        results.append({"structured_content": {"container_file_citations": [{**citation, "file_id": "different"}]}})
        with self.assertRaises(ValueError):
            native.toolbox_file_citation(results, "report.html")

    def test_powerpoint_marker_is_written_to_every_slide_note(self):
        from pptx import Presentation

        deck = Presentation()
        for _ in range(4):
            slide = deck.slides.add_slide(deck.slide_layouts[5])
            slide.notes_slide.notes_text_frame.text = "Source"
        original = io.BytesIO()
        deck.save(original)
        marker = "accept-12345678901234567890123456789012-presentation-brief"
        marked = native.add_presentation_marker(original.getvalue(), marker)
        native.check_pptx(
            marked, "news.pptx", slides=4, speaker_notes=True, marker=marker
        )

    def test_powerpoint_marker_does_not_replace_substantive_speaker_notes(self):
        from pptx import Presentation

        deck = Presentation()
        for _ in range(2):
            slide = deck.slides.add_slide(deck.slide_layouts[5])
            slide.notes_slide.notes_text_frame.text = (
                "accept-12345678901234567890123456789012-presentation-brief"
            )
        output = io.BytesIO()
        deck.save(output)
        with self.assertRaisesRegex(ValueError, "speaker-notes"):
            native.check_pptx(
                output.getvalue(),
                "marker-only.pptx",
                slides=2,
                speaker_notes=True,
                marker=(
                    "accept-12345678901234567890123456789012-"
                    "presentation-brief"
                ),
            )

    def test_powerpoint_rejects_orphan_notes_parts_without_slide_relationships(self):
        from pptx import Presentation

        deck = Presentation()
        for index in range(2):
            slide = deck.slides.add_slide(deck.slide_layouts[5])
            slide.notes_slide.notes_text_frame.text = f"Source {index + 1}"
        original = io.BytesIO()
        deck.save(original)
        copied = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(original.getvalue())) as source,
            zipfile.ZipFile(copied, "w") as destination,
        ):
            for info in source.infolist():
                destination.writestr(info, source.read(info.filename))
            orphan = source.read("ppt/notesSlides/notesSlide1.xml")
            destination.writestr("ppt/notesSlides/notesSlide99.xml", orphan)
        with self.assertRaisesRegex(ValueError, "speaker notes"):
            native.check_pptx(
                copied.getvalue(),
                "orphan-notes.pptx",
                slides=2,
                speaker_notes=True,
            )

    def test_powerpoint_rejects_high_ratio_zip_before_python_pptx_opens_it(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("ppt/large.xml", b"0" * 2_000_000)
        with self.assertRaisesRegex(ValueError, "compression ratio"):
            native.preflight_office_zip(output.getvalue())

    def test_dataverse_create_returns_the_actual_row_identifier(self):
        response = Mock()
        response.headers = {
            "OData-EntityId": (
                "https://example.crm.dynamics.com/api/data/v9.2/"
                f"pfx_aiteammatefeedbacks({TEST_ID})"
            )
        }
        response.raise_for_status.return_value = None
        delete_response = Mock(status_code=204)
        delete_response.raise_for_status.return_value = None
        client = Mock(
            post=AsyncMock(return_value=response),
            delete=AsyncMock(return_value=delete_response),
        )
        data = Dataverse("https://example.crm.dynamics.com")
        with (
            patch.object(data, "_http", new=AsyncMock(return_value=client)),
            patch.object(data, "_headers", new=AsyncMock(return_value={})),
        ):
            row_id = asyncio.run(data.post_created("pfx_aiteammatefeedbacks", {"a": 1}))
            asyncio.run(data.delete("pfx_aiteammatefeedbacks", row_id))
        self.assertEqual(row_id, TEST_ID)
        client.post.assert_awaited_once()
        client.delete.assert_awaited_once()

    def test_feedback_request_is_parsed_only_after_explicit_approval(self):
        marker = "accept-12345678901234567890123456789012-feedback-intake"
        request = (
            f"タイトル「受入 {marker}」、概要「Teams E2E {marker}」、"
            "要件「Work IQ を追跡できること」、目的は新機能提案、"
            "カテゴリはTeamsチャットです。識別子と宛先は承認済みです。"
        )
        parsed = feedback.parse_feedback(request)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.marker, marker)
        self.assertEqual(parsed.title, f"受入 {marker}")
        self.assertIsNone(feedback.parse_feedback(request.replace("承認済み", "未確認")))
        normal = feedback.parse_feedback(
            request.replace(f"受入 {marker}", "チャット通知を改善して")
            .replace(f"Teams E2E {marker}", "通知が複数行で崩れる")
            .replace(marker, "")
        )
        self.assertIsNotNone(normal)
        self.assertEqual(normal.marker, "")
        improvement = feedback.parse_feedback(
            request.replace("目的は新機能提案", "目的は改善要望")
            .replace("カテゴリはTeamsチャット", "カテゴリはTeamsチャット")
        )
        self.assertIsNotNone(improvement)
        self.assertEqual(improvement.purpose, "改善要望")
        ongoing_approval = feedback.parse_feedback(
            request.replace("承認済みです", "承認しています")
        )
        self.assertIsNotNone(ongoing_approval)

    def test_feedback_supports_every_dataverse_choice_value(self):
        for purpose, purpose_value in feedback._PURPOSES.items():
            for category, category_value in feedback._CATEGORIES.items():
                with self.subTest(purpose=purpose, category=category):
                    params = feedback.FeedbackParams(
                        title="choice coverage",
                        summary="Dataverse choices match",
                        requirements="Every selected value must be accepted",
                        purpose=purpose,
                        category=category,
                    )
                    client = Mock()
                    row = {
                        "pfx_aiteammatefeedbackid": feedback.feedback_row_id(
                            params, "owner@example.com"
                        ),
                        "pfx_name": params.title,
                        "pfx_summary": params.summary,
                        "pfx_requirements": params.requirements,
                        "pfx_purpose": purpose_value,
                        "pfx_category": category_value,
                        "pfx_status": 1,
                        "pfx_requestedbyname": "Owner",
                        "pfx_requestedbyemail": "owner@example.com",
                    }
                    client.get = AsyncMock(side_effect=[{"value": []}, row])
                    client.post = AsyncMock()
                    client.delete = AsyncMock()
                    client.close = AsyncMock()
                    with patch.object(feedback, "Dataverse", return_value=client):
                        asyncio.run(feedback.record_feedback(
                            params,
                            url="https://example.crm.dynamics.com",
                            prefix="pfx",
                            requester_name="Owner",
                            requester_email="owner@example.com",
                        ))
                    posted = client.post.await_args.args[1]
                    self.assertEqual(posted["pfx_purpose"], purpose_value)
                    self.assertEqual(posted["pfx_category"], category_value)

        self.assertEqual(
            feedback.feedback_error_code(
                ValueError(
                    "The feedback purpose or category is not a Dataverse choice value."
                )
            ),
            "dataverse-choice-mismatch",
        )

    def test_feedback_create_uses_created_id_and_rolls_back_a_failed_readback(self):
        marker = "accept-12345678901234567890123456789012-feedback-intake"
        params = feedback.FeedbackParams(
            marker=marker,
            title=f"受入 {marker}",
            summary=f"概要 {marker}",
            requirements="Work IQ と fallback を追跡",
        )
        client = Mock()
        row_id = feedback.feedback_row_id(params, "owner@example.com")
        client.post = AsyncMock()
        client.delete = AsyncMock()
        client.close = AsyncMock()
        row = {
            "pfx_aiteammatefeedbackid": row_id,
            "pfx_name": params.title,
            "pfx_summary": params.summary,
            "pfx_requirements": params.requirements,
            "pfx_purpose": 2,
            "pfx_category": 3,
            "pfx_status": 1,
            "pfx_requestedbyname": "Owner",
            "pfx_requestedbyemail": "owner@example.com",
        }
        client.get = AsyncMock(side_effect=[{"value": []}, row])
        with patch.object(feedback, "Dataverse", return_value=client):
            result = asyncio.run(feedback.record_feedback(
                params, url="https://example.crm.dynamics.com",
                prefix="pfx", requester_name="Owner", requester_email="owner@example.com",
            ))
        self.assertEqual(result, {
            "id": row_id,
            "title": params.title, "reused": False,
        })
        client.post.assert_awaited_once()
        self.assertIn(
            row_id,
            client.get.await_args_list[-1].args[0],
        )
        self.assertEqual(client.get.await_count, 2)
        client.delete.assert_not_awaited()
        client.close.assert_awaited_once()

        failed_readback = {**row, "pfx_requestedbyemail": None}
        failed_readback["pfx_aiteammatefeedbackid"] = row_id
        rollback_client = Mock()
        rollback_client.get = AsyncMock(side_effect=[{"value": []}, failed_readback])
        rollback_client.post = AsyncMock()
        rollback_client.delete = AsyncMock()
        rollback_client.close = AsyncMock()
        with patch.object(feedback, "Dataverse", return_value=rollback_client):
            with self.assertRaisesRegex(ValueError, "exact created feedback"):
                asyncio.run(feedback.record_feedback(
                    params, url="https://example.crm.dynamics.com",
                    prefix="pfx", requester_name="Owner",
                    requester_email="owner@example.com",
                ))
        rollback_client.delete.assert_awaited_once_with(
            "pfx_aiteammatefeedbacks",
            row_id,
            ignore_missing=True,
        )

    def test_feedback_retry_reuses_one_exact_existing_row(self):
        marker = "accept-12345678901234567890123456789012-feedback-intake"
        params = feedback.FeedbackParams(
            marker=marker, title=f"受入 {marker}",
            summary=f"概要 {marker}", requirements="再試行しても一件だけ",
        )
        row = {
            "pfx_aiteammatefeedbackid": "row-id",
            "pfx_name": params.title,
            "pfx_summary": params.summary,
            "pfx_requirements": params.requirements,
            "pfx_purpose": 2,
            "pfx_category": 3,
            "pfx_status": 1,
            "pfx_requestedbyname": "Owner",
            "pfx_requestedbyemail": "owner@example.com",
        }
        client = Mock()
        client.get = AsyncMock(return_value={"value": [row]})
        client.post = AsyncMock()
        client.delete = AsyncMock()
        client.close = AsyncMock()
        with patch.object(feedback, "Dataverse", return_value=client):
            result = asyncio.run(feedback.record_feedback(
                params, url="https://example.crm.dynamics.com",
                prefix="pfx", requester_name="Owner",
                requester_email="owner@example.com",
            ))
        self.assertEqual(result, {
            "id": "row-id", "title": params.title, "reused": True,
        })
        client.post.assert_not_awaited()
        client.delete.assert_not_awaited()

    def test_feedback_ambiguous_post_result_reuses_verified_same_id_without_deleting_it(self):
        params = feedback.FeedbackParams(
            title="通知を改善", summary="複数行が崩れる",
            requirements="再試行しても一件だけ",
        )
        row_id = feedback.feedback_row_id(params, "owner@example.com")
        row = {
            "pfx_aiteammatefeedbackid": row_id,
            "pfx_name": params.title,
            "pfx_summary": params.summary,
            "pfx_requirements": params.requirements,
            "pfx_purpose": 2,
            "pfx_category": 3,
            "pfx_status": 1,
            "pfx_requestedbyname": "Owner",
            "pfx_requestedbyemail": "owner@example.com",
        }
        client = Mock()
        client.get = AsyncMock(side_effect=[{"value": []}, row])
        client.post = AsyncMock()
        client.delete = AsyncMock()
        client.close = AsyncMock()
        # The agent catches only transport-specific failures, so model a real httpx failure.
        import httpx
        client.post.side_effect = httpx.TransportError("outcome unknown")
        with patch.object(feedback, "Dataverse", return_value=client):
            result = asyncio.run(feedback.record_feedback(
                params, url="https://example.crm.dynamics.com",
                prefix="pfx", requester_name="Owner",
                requester_email="owner@example.com",
            ))
        self.assertEqual(result["id"], row_id)
        self.assertTrue(result["reused"])
        client.delete.assert_not_awaited()

    def test_work_iq_failure_blocks_alternate_calendar_mail_and_teams_routes(self):
        async def exercise(failed_tool):
            brain = CopilotBrain.__new__(CopilotBrain)
            brain._work_iq_failed = False
            brain._channel = "msteams"
            brain._user_message = "承認します"
            with semantic_scope(overlay.__name__, brain._user_message, authorized=True):
                brain._semantic_context = current_context()
            graph_tools = (
                "mcp_CalendarTools-CreateEvent", "mcp_MailTools-sendMail",
                "mcp_TeamsServer-postMessage", "mcp__mcp_TeamsServer__postMessage",
                "mcp_graph_sendmail", "post_requester_notice", "share_stored_file",
            )
            self.assertIsNone(await brain._pre_tool_use({"toolName": graph_tools[0]}, None))
            self.assertIsNone(await brain._pre_tool_use({"toolName": "share_stored_file"}, None))
            outcome = await brain._post_tool_use_failure({
                "toolName": failed_tool, "error": "Access denied by WorkIQ policy.",
            }, None)
            self.assertIn("Do not repeat", outcome["additionalContext"])
            for name in graph_tools:
                with self.subTest(failed_tool=failed_tool, blocked_tool=name):
                    decision = await brain._pre_tool_use({"toolName": name}, None)
                    self.assertEqual(decision["permissionDecision"], "deny")
            self.assertIsNone(await brain._pre_tool_use({"toolName": "show_own_profile_photo"}, None))

        for failed_tool in ("workiq-do_action", "create_entity", "get_calendar_availability", "send_approved_email"):
            asyncio.run(exercise(failed_tool))

    def test_structured_work_iq_failure_blocks_alternate_routes_without_unfencing_output(self):
        async def exercise():
            brain = CopilotBrain.__new__(CopilotBrain)
            brain._work_iq_failed = False
            brain._channel = "msteams"
            brain._user_message = "承認します"
            brain._fence = Mock()
            brain._fence.wrap_tool_result.return_value = "fenced"
            alternative = {"toolName": "mcp_CalendarTools-CreateEvent"}
            successful = {"structuredContent": {"results": [{"statusCode": 200}]}}
            outcome = await brain._post_tool_use({"toolName": "workiq-fetch", "toolResult": successful}, None)
            self.assertNotIn("additionalContext", outcome)
            self.assertIsNone(await brain._pre_tool_use(alternative, None))
            for result in ({"isError": True}, {"structuredContent": {"results": [{"statusCode": 403}]}}):
                brain._work_iq_failed = False
                outcome = await brain._post_tool_use({"toolName": "mcp__workiq__fetch", "toolResult": result}, None)
                self.assertEqual(outcome["modifiedResult"], "fenced")
                self.assertIn("Do not repeat", outcome["additionalContext"])
                decision = await brain._pre_tool_use(alternative, None)
                self.assertEqual(decision["permissionDecision"], "deny")

        asyncio.run(exercise())

    def test_approved_work_iq_chat_post_preserves_breaks_and_escapes_text(self):
        async def exercise():
            brain = CopilotBrain.__new__(CopilotBrain)
            brain._work_iq_failed = False
            brain._channel = "msteams"
            body = {"contentType": "text", "content": "ヒアリング 🚀\r\n\r\n1. A & B\r2. <at>文字</at>"}
            args = {"parentUrl": "/chats/chat/messages", "jsonBody": json.dumps({"body": body, "importance": "normal"})}
            invocation = {"toolName": "mcp__workiq__create_entity", "toolArgs": args}
            brain._user_message = "この投稿を書式を確認したい"
            self.assertEqual((await brain._pre_tool_use(invocation, None))["permissionDecision"], "deny")
            brain._user_message = "この内容で投稿してください"
            with semantic_scope(overlay.__name__, brain._user_message, authorized=True):
                brain._semantic_context = current_context()
            result = await brain._pre_tool_use(invocation, None)
            self.assertEqual(result["modifiedArgs"]["parentUrl"], args["parentUrl"])
            self.assertEqual(json.loads(result["modifiedArgs"]["jsonBody"]), {
                "body": {
                    "contentType": "html",
                    "content": "ヒアリング 🚀<br><br>1. A &amp; B<br>2. &lt;at&gt;文字&lt;/at&gt;",
                },
                "importance": "normal",
            })
            self.assertEqual(json.loads(args["jsonBody"])["body"], body)
            for other in (
                {**args, "parentUrl": "/chats"},
                {**args, "jsonBody": json.dumps({"body": {"contentType": "text", "content": "短い通知"}})},
                {**args, "jsonBody": json.dumps({"body": {"contentType": "html", "content": "<p>通知</p>\n<p>次</p>"}})},
            ):
                self.assertIsNone(await brain._pre_tool_use({**invocation, "toolArgs": other}, None))
            malformed = {**args, "jsonBody": json.dumps({"body": {"contentType": False, "content": "通知"}})}
            self.assertEqual(
                (await brain._pre_tool_use({**invocation, "toolArgs": malformed}, None))["permissionDecision"], "deny",
            )

        asyncio.run(exercise())

    def test_work_iq_chat_post_normalizes_object_only_after_approval(self):
        async def exercise():
            brain = CopilotBrain.__new__(CopilotBrain)
            brain._work_iq_failed = False
            brain._channel = "msteams"
            for content_type, content, expected in (
                ("text", "共有 📣\n\nA & B", {"contentType": "html", "content": "共有 📣<br><br>A &amp; B"}),
                ("text", "短い通知", {"contentType": "text", "content": "短い通知"}),
                ("html", "<p>承認済み</p>", {"contentType": "html", "content": "<p>承認済み</p>"}),
            ):
                body = {"contentType": content_type, "content": content}
                raw = {"body": body, "importance": "normal"}
                args = {"parentUrl": "/chats/chat/messages", "jsonBody": raw}
                event = {"toolName": "mcp__workiq__create_entity", "toolArgs": args}
                brain._user_message = "この投稿を書式を確認したい"
                brain._semantic_context = None
                self.assertEqual((await brain._pre_tool_use(event, None))["permissionDecision"], "deny")
                brain._user_message = "この内容で投稿してください"
                with semantic_scope(overlay.__name__, brain._user_message, authorized=True):
                    brain._semantic_context = current_context()
                updated = (await brain._pre_tool_use(event, None))["modifiedArgs"]
                self.assertEqual(updated["parentUrl"], args["parentUrl"])
                self.assertEqual(json.loads(updated["jsonBody"]), {"body": expected, "importance": "normal"})
                self.assertEqual(raw["body"], {"contentType": content_type, "content": content})
            args["jsonBody"] = {"body": {"contentType": "text", "content": []}}
            denied = await brain._pre_tool_use(event, None)
            self.assertEqual(denied["permissionDecision"], "deny")
            self.assertIn("body.content", denied["permissionDecisionReason"])

        asyncio.run(exercise())

    def test_conversation_assets_reuse_a_small_preview_without_storing_base64(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as temporary:
            stream = io.BytesIO()
            Image.new("RGB", (1600, 1200), "blue").save(stream, format="PNG")
            data = stream.getvalue()
            assets = ConversationAssets("chat-id", Path(temporary))
            identifier = assets.remember_output_image(data, "image/png", "富士山.png")
            stored = assets.path.read_text(encoding="utf-8")
            self.assertIn(identifier, stored)
            self.assertNotIn(base64.b64encode(data).decode(), stored)
            text = "先ほどの画像をPowerPointに使って"
            with semantic_scope(overlay.__name__, text, reference="image"):
                result = asyncio.run(assets.recall(text, AsyncMock()))
            self.assertIsNotNone(result)
            blob = next(item for item in result.attachments if item["type"] == "blob")
            self.assertEqual(blob["mimeType"], "image/jpeg")
            self.assertLess(len(base64.b64decode(blob["data"])), len(data) // 2)
            self.assertTrue(any(item["type"] == "file" for item in result.attachments))

    def test_current_image_attachment_uses_a_small_preview_but_keeps_the_full_path(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "large.png"
            image = Image.new("RGB", (1600, 1200), "green")
            image.save(path)
            incoming = IncomingFile(path.name, "image/png", path, path.stat().st_size)
            blob = next(item for item in incoming.sdk_attachments() if item["type"] == "blob")
            self.assertEqual(blob["mimeType"], "image/jpeg")
            self.assertLess(len(base64.b64decode(blob["data"])), incoming.size // 2)
            file_item = next(item for item in incoming.sdk_attachments() if item["type"] == "file")
            self.assertEqual(Path(file_item["path"]), path)

    def test_conversation_image_builds_editable_presentation_with_exact_bytes(self):
        from PIL import Image

        marker = "accept-12345678901234567890123456789012-presentation-history"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image_path = root / "image.jpg"
            Image.new("RGB", (1200, 800), "navy").save(image_path, format="JPEG")
            expected = image_path.read_bytes()
            output = root / f"{marker}.pptx"
            build_presentation(
                image_path, output, title="履歴画像", marker=marker,
                brief="会話の画像をそのまま使う",
            )
            with zipfile.ZipFile(output) as archive:
                slides = [
                    name for name in archive.namelist()
                    if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
                ]
                media = [
                    name for name in archive.namelist()
                    if name.startswith("ppt/media/")
                ]
                slide_text = b"".join(archive.read(name) for name in slides)
                self.assertEqual(len(slides), 3)
                self.assertIn(marker.encode(), slide_text)
                self.assertIn(
                    hashlib.sha256(expected).hexdigest(),
                    {hashlib.sha256(archive.read(name)).hexdigest() for name in media},
                )

    def test_work_iq_ask_does_not_treat_denial_or_partial_availability_as_success(self):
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

    def test_work_iq_get_schedule_strips_event_details_and_error_codes_are_safe(self):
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
        self.assertEqual(calendar.work_iq_availability_error(ValueError("workiq-policy-denied")),
                         "workiq-policy-denied")
        self.assertEqual(calendar.work_iq_availability_error(ValueError("private PII and spaces")),
                         "workiq-invalid-result")
        self.assertEqual(
            calendar.work_iq_availability_error(ExceptionGroup("mcp", [TimeoutError("transport")])),
            "workiq-transport",
        )
        self.assertEqual(
            calendar.work_iq_availability_error(ExceptionGroup(
                "mcp", [TimeoutError("transport"), ValueError("workiq-policy-denied")]
            )),
            "workiq-policy-denied",
        )

    def test_calendar_work_iq_denial_does_not_call_graph_calendar(self):
        params = calendar.AvailabilityParams(address="owner@example.com", start="2026-03-03T09:00:00+09:00",
                                             end="2026-03-03T10:00:00+09:00")
        activity = SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"), conversation=SimpleNamespace(id="chat"),
            type="message", channel_id="msteams", id="message", text="空き状況",
        )
        for token, code in (("workiq-token", "workiq-policy-denied"), (None, "workiq-token-unavailable")):
            with (
                self.subTest(token=token),
                patch.object(calendar, "read_work_iq_availability",
                             new=AsyncMock(side_effect=ValueError("workiq-policy-denied"))) as read,
                patch.object(calendar, "verify_private_agent_chat", new=AsyncMock()) as verify,
                patch.object(calendar.httpx, "AsyncClient") as graph,
                patch.object(calendar, "define_tool", side_effect=lambda _name, **kwargs: kwargs["handler"]),
            ):
                handler = calendar.build_calendar_availability(
                    activity=activity, graph_token=AsyncMock(side_effect=["identity-token", token]),
                    owner="owner", agent="agent", internal_domains="example.com", version="1",
                )
                result = asyncio.run(handler(params, None))
                self.assertEqual(result.error, code)
                verify.assert_awaited_once()
                self.assertEqual(read.await_count, int(token is not None))
                graph.assert_called_once()
                graph.return_value.__aenter__.return_value.post.assert_not_awaited()

    def test_calendar_aliases_are_resolved_before_any_calendar_lookup(self):
        params = calendar.AvailabilityParams(start="2026-03-03T09:00:00+09:00",
                                             end="2026-03-03T10:00:00+09:00")
        self.assertEqual(
            calendar.resolve_availability_address(
                params, "Owner@Example.com", "Teammate@Example.com"
            ).address,
            "owner@example.com",
        )
        teammate = params.model_copy(update={"address": "teammate"})
        self.assertEqual(
            calendar.resolve_availability_address(
                teammate, "owner@example.com", "Teammate@Example.com"
            ).address,
            "teammate@example.com",
        )
        with self.assertRaisesRegex(ValueError, "address-unavailable"):
            calendar.resolve_availability_address(params, "", "teammate@example.com")

    def test_calendar_candidate_requests_are_routed_away_from_generic_work_iq_read(self):
        for text, read_only in (("次の平日の空きから会議候補を2つ調べて", True),
                                ("この会議を明日10時に作成して", False)):
            with semantic_scope(overlay.__name__, text, availability_only=read_only):
                self.assertEqual(calendar.is_calendar_availability_request(text), read_only)

    def test_calendar_rejects_an_external_or_multi_address_query(self):
        for address in ("someone@example.org", "other@example.com,owner@example.com"):
            params = calendar.AvailabilityParams(address=address, start="2026-03-03T00:00:00Z",
                                                 end="2026-03-03T01:00:00Z")
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, "internal domain"):
                calendar.calendar_request(params, {"example.com"})

    def test_calendar_writes_route_to_deterministic_work_iq_tools(self):
        self.assertEqual(
            calendar_writes.calendar_write_recovery_tool(
                "workiq-create_entity", {"parentUrl": "/me/events"}
            ),
            "create_calendar_event",
        )
        self.assertEqual(
            calendar_writes.calendar_write_recovery_tool(
                "workiq-delete_entity", {"entityUrl": "/me/events/event-id"}
            ),
            "cancel_calendar_event",
        )
        self.assertIsNone(calendar_writes.calendar_write_recovery_tool(
            "workiq-create_entity", {"parentUrl": "/me/messages"}
        ))

    def test_calendar_write_addresses_and_duration_are_bounded(self):
        self.assertEqual(
            calendar_writes.calendar_address(
                "requester", "owner@example.com", "agent@example.com", {"example.com"}
            ),
            "owner@example.com",
        )
        with self.assertRaisesRegex(ValueError, "internal attendee"):
            calendar_writes.calendar_address(
                "other@example.org", "owner@example.com", "agent@example.com", {"example.com"}
            )
        params = calendar_writes.CreateEventParams(
            subject="test", start="2026-03-03T09:00:00+09:00",
            end="2026-03-03T09:30:00+09:00",
        )
        start, end = calendar_writes.event_dates(params.start, params.end)
        self.assertEqual(start["timeZone"], "UTC")
        self.assertNotEqual(start, end)
        with self.assertRaisesRegex(ValueError, "duration"):
            calendar_writes.event_dates(
                params.start, params.start.replace(minute=0, second=1)
            )
        grouped = ExceptionGroup("mcp", [
            TimeoutError("transport"),
            calendar_writes.CalendarWriteBlocked(
                "workiq-http-403", "policy denied"
            ),
        ])
        self.assertEqual(
            calendar_writes.calendar_error_code(grouped), "workiq-http-403"
        )

    def test_calendar_writes_never_request_graph_after_work_iq_denial_or_ambiguous_result(self):
        activity = SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"), conversation=SimpleNamespace(id="chat"),
            type="message", channel_id="msteams", id="message", text="承認します",
        )
        denied = calendar_writes.CalendarWriteBlocked("workiq-http-403", "denied")
        not_organizer = {"results": [{"statusCode": 200, "data": {"value": [
            {"id": "event-id", "subject": "test", "isOrganizer": False},
        ]}}]}
        for mode, work_iq_result, code in (
            ("create", denied, "workiq-http-403"),
            ("create", {"statusCode": 200}, "workiq-invalid-result"),
            ("cancel", denied, "workiq-http-403"),
            ("cancel", not_organizer, "workiq-event-unresolved"),
        ):
            token = AsyncMock(return_value="workiq-token")
            with (
                self.subTest(mode=mode, code=code),
                patch.object(calendar_writes, "work_iq_payload",
                             new=AsyncMock(side_effect=[work_iq_result])) as call,
                patch.object(calendar_writes, "define_tool",
                             side_effect=lambda _name, **kwargs: kwargs["handler"]),
            ):
                create, cancel = calendar_writes.build_calendar_write_tools(
                    activity=activity, graph_token=token, owner="owner", agent="agent",
                    internal_domains="example.com", version="1",
                    owner_address="owner@example.com", agent_address="agent@example.com",
                )
                if mode == "create":
                    result = asyncio.run(create(calendar_writes.CreateEventParams(
                        subject="test", start="2026-03-03T09:00:00+09:00", end="2026-03-03T09:30:00+09:00",
                    ), None))
                else:
                    result = asyncio.run(cancel(calendar_writes.CancelEventParams(subject="test"), None))
                self.assertEqual(result.error, code)
                token.assert_awaited_once_with(calendar_writes.WORK_IQ_SCOPE)
                call.assert_awaited_once()

    def test_work_iq_requires_verified_teams_context_before_exposing_people_search(self):
        context = SimpleNamespace(activity=SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"), conversation=SimpleNamespace(id="chat"),
            type="message", channel_id="email", id="message", text="社員を探してください",
        ))
        token = AsyncMock()
        tools = work_iq.build_work_iq_tools(
            context=context, owner="owner", agent=TEST_ID, graph_token=token,
        )
        self.assertEqual(tools, [])
        token.assert_not_awaited()

    def test_work_iq_people_path_uses_active_member_directory_search(self):
        path = work_iq.people_search_path("MOD", 10)
        query = parse_qs(urlsplit(path).query)
        self.assertTrue(path.startswith("/users?"))
        self.assertEqual(query["$search"], ['"displayName:MOD"'])
        self.assertEqual(
            query["$filter"], ["accountEnabled eq true and userType eq 'Member'"]
        )
        self.assertIn("displayName", query["$select"][0])
        self.assertEqual(query["$top"], ["10"])
        with self.assertRaisesRegex(ValueError, "invalid"):
            work_iq.people_search_path('MOD" OR 1', 10)

    def test_work_iq_people_result_returns_only_verified_directory_rows(self):
        result = SimpleNamespace(
            is_error=False,
            structured_content={"results": [{
                "statusCode": 200,
                "data": {"value": [
                    {
                        "id": "person-id",
                        "displayName": "MOD Administrator",
                        "mail": "mod@example.com",
                        "userPrincipalName": "mod@example.com",
                        "jobTitle": "Administrator",
                        "department": "IT",
                        "officeLocation": "Tokyo",
                        "accountEnabled": True,
                        "userType": "Member",
                    },
                    {
                        "id": "disabled",
                        "displayName": "Old MOD",
                        "accountEnabled": False,
                    },
                ]},
            }]},
        )
        self.assertEqual(work_iq.people_result(result), [{
            "id": "person-id",
            "displayName": "MOD Administrator",
            "mail": "mod@example.com",
            "userPrincipalName": "mod@example.com",
            "jobTitle": "Administrator",
            "department": "IT",
            "officeLocation": "Tokyo",
        }])

    def test_work_iq_people_tool_does_not_report_absent_when_delegation_is_missing(self):
        context = SimpleNamespace(activity=SimpleNamespace(
            from_property=SimpleNamespace(aad_object_id="owner"),
            conversation=SimpleNamespace(id="chat"),
            type="message",
            channel_id="msteams",
            id="message",
            text="社員を検索してください",
        ))

        async def graph_token(scope):
            return "graph-token" if scope == work_iq.GRAPH_SCOPE else None

        with (
            patch.object(work_iq, "define_tool", side_effect=lambda name, **kwargs: kwargs["handler"]),
            patch.object(work_iq, "verify_private_agent_chat", new=AsyncMock()),
        ):
            search, = work_iq.build_work_iq_tools(
                context=context,
                owner="owner",
                agent=TEST_ID,
                graph_token=graph_token,
            )
            result = asyncio.run(
                search(work_iq.PeopleSearchParams(query="MOD"), None)
            )
        self.assertTrue(result.result_type == "failure")
        self.assertEqual(result.error, "workiq-token-unavailable")
        self.assertIn("Do not claim that the employee is absent", result.text_result_for_llm)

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

    def test_grant_accepts_readback_identity_from_the_grant_response(self):
        url = "https://example.sharepoint.com/requester"
        response = Mock(status_code=200)
        response.json.return_value = {
            "value": [{
                "id": "specific-people-permission",
                "link": {"scope": "users"},
                "grantedToIdentitiesV2": [{
                    "user": {"id": "requester"},
                }],
            }]
        }
        verification = Mock()
        verification.json.return_value = {
            "roles": ["read"],
            "link": {"scope": "users"},
        }
        client = Mock(
            post=AsyncMock(return_value=response),
            get=AsyncMock(return_value=verification),
        )
        self.assertEqual(
            asyncio.run(grant_requester_read(
                client, {}, "new-file", url, "requester"
            )),
            url,
        )
        verification.json.return_value["roles"].append("write")
        with self.assertRaisesRegex(ValueError, "read-only link"):
            asyncio.run(grant_requester_read(
                client, {}, "new-file", url, "requester"
            ))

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


class HarnessToolGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_sdk_callback_uses_the_turn_trace_and_restores_its_original_context(self):
        from copilot import Tool
        from copilot.tools import ToolInvocation, ToolResult
        from opentelemetry import context
        from native_tool_overlay.copilot_brain import HarnessToolGate

        async def handler(_invocation):
            self.assertEqual(context.get_value("harness-request"), "current-turn")
            return ToolResult(result_type="success", text_result_for_llm="done")

        gate = HarnessToolGate("session", [Tool(name="operation", description="", handler=handler)])
        original = context.get_value("harness-request")
        token = context.attach(context.set_value("harness-request", "current-turn"))
        try:
            gate.begin()
        finally:
            context.detach(token)
        gate.authorize({"sessionId": "session", "toolCallId": "call", "toolName": "operation",
                        "toolArgs": {}}, None)
        result = await gate.tools[0].handler(ToolInvocation(
            session_id="session", tool_call_id="call", tool_name="operation", arguments={},
        ))
        self.assertEqual(result.result_type, "success")
        self.assertEqual(context.get_value("harness-request"), original)
        gate.end()

    async def test_sdk_approval_is_bound_to_session_tool_arguments_and_single_execution(self):
        from copilot import Tool
        from copilot.tools import ToolInvocation, ToolResult
        from native_tool_overlay.copilot_brain import HarnessToolGate

        for field, value in (("session_id", "other"), ("tool_name", "other"),
                             ("arguments", {"value": 2}), ("tool_call_id", "other"),
                             ("tool_call_id", "")):
            with self.subTest(field=field):
                handler = AsyncMock(return_value=ToolResult(result_type="success", text_result_for_llm="done"))
                gate = HarnessToolGate("session", [
                    Tool(name="operation", description="", handler=handler, skip_permission=True),
                ])
                self.assertFalse(gate.tools[0].skip_permission)
                gate.begin()
                gate.authorize({"sessionId": "session", "toolCallId": "call", "toolName": "operation",
                                "toolArgs": {"value": 1}}, None)
                invocation = ToolInvocation(session_id="session", tool_call_id="call", tool_name="operation",
                                            arguments={"value": 1})
                setattr(invocation, field, value)
                result = await gate.tools[0].handler(invocation)
                self.assertEqual(result.error, "harness-route-required")
                handler.assert_not_awaited()

        handler = AsyncMock(return_value=ToolResult(result_type="success", text_result_for_llm="done"))
        gate = HarnessToolGate("session", [Tool(name="operation", description="", handler=handler)])
        gate.begin()
        data = {"sessionId": "session", "toolCallId": "call", "toolName": "operation", "toolArgs": {"value": 1}}
        invocation = ToolInvocation(session_id="session", tool_call_id="call", tool_name="operation",
                                    arguments={"value": 1})
        self.assertEqual((await gate.tools[0].handler(invocation)).error, "harness-route-required")
        gate.authorize(data, None)
        self.assertEqual((await gate.tools[0].handler(invocation)).result_type, "success")
        gate.authorize(data, None)
        self.assertEqual((await gate.tools[0].handler(invocation)).error, "harness-route-required")
        handler.assert_awaited_once()

    async def test_denial_end_of_turn_and_modified_arguments_remain_enforced(self):
        from copilot import Tool
        from copilot.tools import ToolInvocation, ToolResult
        from native_tool_overlay.copilot_brain import HarnessToolGate

        handler = AsyncMock(return_value=ToolResult(result_type="success", text_result_for_llm="done"))
        gate = HarnessToolGate("session", [Tool(name="operation", description="", handler=handler)])
        data = {"sessionId": "session", "toolCallId": "call", "toolName": "operation", "toolArgs": {"value": 1}}
        invocation = ToolInvocation(session_id="session", tool_call_id="call", tool_name="operation",
                                    arguments={"value": 2})
        for decision in ("deny", "ask"):
            gate.begin()
            gate.authorize(data, {"permissionDecision": decision})
            self.assertEqual((await gate.tools[0].handler(invocation)).error, "harness-route-required")
        handler.assert_not_awaited()
        gate.begin()
        gate.authorize(data, {"modifiedArgs": {"value": 2}})
        self.assertEqual((await gate.tools[0].handler(invocation)).result_type, "success")
        handler.assert_awaited_once()
        gate.begin()
        gate.authorize(data, {"modifiedArgs": {"value": 2}})
        gate.end()
        self.assertEqual((await gate.tools[0].handler(invocation)).error, "harness-route-required")
        handler.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
