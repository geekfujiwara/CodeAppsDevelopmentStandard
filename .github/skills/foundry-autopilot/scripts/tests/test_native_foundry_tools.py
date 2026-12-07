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
from unittest.mock import ANY, AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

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
    mcp_servers_from_responses_tools, responses_mcp_tool, work_iq_ask_verified,
    work_iq_fallback_guidance,
)
from native_tool_overlay import work_iq_tools as work_iq  # noqa: E402

TEST_ID = str(UUID(int=1))


class NativeToolEvidenceTests(unittest.TestCase):
    def test_approved_mail_uses_exact_graph_fallback_after_work_iq_policy_denial(self):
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
                new=AsyncMock(side_effect=mail_writes.WorkIQMailPolicyRejected(
                    "workiq-http-403", "denied"
                )),
            ),
            patch.object(
                mail_writes,
                "verify_private_agent_chat",
                new=AsyncMock(),
            ),
            patch.object(
                mail_writes, "send_with_graph", new=AsyncMock()
            ) as send_graph,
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
        self.assertIn("Sent one internal email", result)
        send_graph.assert_awaited_once_with(
            ANY,
            "graph-token",
            "owner@example.com",
            "subject",
            "body",
        )
        duplicate = asyncio.run(handler(
            mail_writes.SendEmailParams(
                recipient="requester",
                subject="subject",
                body="body",
            ),
            None,
        ))
        self.assertEqual(duplicate.error, "duplicate-mail-attempt")
        self.assertEqual(send_graph.await_count, 1)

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
            patch.object(
                mail_writes, "send_with_graph", new=AsyncMock()
            ) as send_graph,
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
        send_graph.assert_not_awaited()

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
                "webUrl": "https://example.sharepoint.com/org",
            }
        }
        client = Mock(
            put=AsyncMock(return_value=uploaded),
            post=AsyncMock(return_value=linked),
        )
        asyncio.run(file_delivery.save_and_link(
            client, {}, "new.pptx", b"pptx"
        ))
        self.assertIn(
            "conflictBehavior=rename",
            client.put.await_args.args[0],
        )
        self.assertNotIn(
            "conflictBehavior=replace",
            client.put.await_args.args[0],
        )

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

    def test_deliver_file_binds_interactive_files_to_the_authenticated_requester(self):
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

        payload = {
            "output": [
                {"type": "code_interpreter_call", "status": "completed"},
                {
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": "created",
                        "annotations": [{
                            "type": "container_file_citation",
                            "filename": "news.pptx",
                            "container_id": "container",
                            "file_id": "file",
                        }],
                    }],
                },
            ],
        }
        generated = Mock(content=pptx_data)
        generated.raise_for_status.return_value = None
        completion = Mock()
        completion.raise_for_status.return_value = None
        completion.json.return_value = payload
        client = Mock(
            post=AsyncMock(return_value=completion),
            get=AsyncMock(return_value=generated),
        )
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
                endpoint="https://example.services.ai.azure.com",
                model="model",
                model_token=token_provider,
                graph_token=graph_token,
                requester="owner-id",
                on_document=delivered,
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
        self.assertIn("/containers/container/files/file/content", client.get.await_args.args[0])
        self.assertEqual(saved.await_args.args[2], "news.pptx")
        self.assertEqual(saved.await_args.args[3], pptx_data)
        self.assertEqual(saved.await_args.kwargs["requester"], "owner-id")
        delivered.assert_awaited_once_with(
            "news.pptx", "https://example.sharepoint.com/specific-link"
        )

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
            native.preflight_pptx_zip(output.getvalue())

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

    def test_feedback_requester_is_bound_to_the_verified_owner_identity(self):
        self.assertEqual(
            feedback.verified_requester(
                "owner-id", "Owner", "owner-id", "owner@example.com"
            ),
            ("Owner", "owner@example.com"),
        )
        self.assertIsNone(
            feedback.verified_requester(
                "other-id", "Other", "owner-id", "owner@example.com"
            )
        )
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

    def test_policy_denied_work_iq_calendar_write_guides_the_same_turn_fallback(self):
        for tool_name in ("workiq-create_entity", "create_entity"):
            with self.subTest(tool_name=tool_name):
                guidance = work_iq_fallback_guidance(
                    tool_name,
                    {"parentUrl": "/me/events"},
                    "Access denied by WorkIQ policy.",
                )
                self.assertIn("mcp_CalendarTools", guidance)
                self.assertIn("same approved event values", guidance)
        self.assertIsNone(work_iq_fallback_guidance(
            "workiq-create_entity", {"parentUrl": "/me/events"}, "network timeout"
        ))
        self.assertIsNone(work_iq_fallback_guidance(
            "create_entity", {"parentUrl": "/unrelated"}, "Access denied by policy."
        ))
        self.assertIn("mcp_CalendarTools", work_iq_fallback_guidance(
            "workiq-create_entity", {"parentUrl": "/me/events"}, "The action is not allowed."
        ))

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
            result = asyncio.run(assets.recall("先ほどの画像をPowerPointに使って", AsyncMock()))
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
        self.assertTrue(calendar.is_calendar_availability_request(
            "次の平日の空きから会議候補を2つ調べて"
        ))
        self.assertTrue(calendar.is_calendar_availability_request(
            "Calendar availability for two meeting times"
        ))
        self.assertFalse(calendar.is_calendar_availability_request(
            "この会議を明日10時に作成して"
        ))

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

    def test_calendar_writes_route_work_iq_tools_to_deterministic_fallback_tools(self):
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
        grouped = BaseExceptionGroup("mcp", [
            RuntimeError("transport"),
            calendar_writes.CalendarWriteBlocked(
                "workiq-http-403", "policy denied"
            ),
        ])
        self.assertEqual(
            calendar_writes.fallback_code(grouped), "workiq-http-403"
        )

    def test_calendar_cancel_verifies_organizer_before_graph_delete(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "value": [{
                "id": "event-id", "subject": "test",
                "organizer": {"emailAddress": {"address": "agent@example.com"}},
            }]
        }
        deleted = Mock(status_code=204)
        deleted.raise_for_status.return_value = None
        client = Mock(
            get=AsyncMock(return_value=response),
            delete=AsyncMock(return_value=deleted),
        )
        with patch.object(calendar_writes, "verify_private_agent_chat", new=AsyncMock()):
            asyncio.run(calendar_writes.cancel_with_graph(
                client, "token", "chat", "owner-id", "agent-id",
                "agent@example.com", "test",
            ))
        client.delete.assert_awaited_once()
        client.delete.reset_mock()
        with patch.object(calendar_writes, "verify_private_agent_chat", new=AsyncMock()):
            with self.assertRaisesRegex(ValueError, "organized by another"):
                asyncio.run(calendar_writes.cancel_with_graph(
                    client, "token", "chat", "owner-id", "agent-id",
                    "other@example.com", "test",
                ))
        client.delete.assert_not_awaited()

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
                ask, _read, _people = work_iq.build_work_iq_tools(
                    context=context, endpoint="endpoint", owner="owner", zone="Asia/Tokyo",
                    agent=TEST_ID,
                    graph_token=graph, foundry_token=token,
                )
            result = asyncio.run(ask(work_iq.AskParams(), None))
        self.assertEqual(result.error, "no-caller-context")
        graph.assert_not_awaited()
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
            _ask, _read, search = work_iq.build_work_iq_tools(
                context=context,
                endpoint="endpoint",
                owner="owner",
                agent=TEST_ID,
                zone="Asia/Tokyo",
                graph_token=graph_token,
                foundry_token=AsyncMock(return_value="foundry-token"),
            )
            result = asyncio.run(
                search(work_iq.PeopleSearchParams(query="MOD"), None)
            )
        self.assertTrue(result.result_type == "failure")
        self.assertEqual(result.error, "workiq-token-unavailable")
        self.assertIn("Do not claim that the employee is absent", result.text_result_for_llm)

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


if __name__ == "__main__":
    unittest.main()
