from copilot.tools import ToolInvocation
import io
import json
import unittest
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx
from anyio import create_task_group
from docx import Document
from docx.oxml.ns import qn
from mcp.types import CallToolResult
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches

from importlib import import_module
from test_attachment_and_colleague_overlay import _load_overlay_package

PKG = _load_overlay_package()
office = import_module(f"{PKG}.office_documents")
generated = import_module(f"{PKG}.generated_documents")
FOLDER, GeneratedDocuments = generated.FOLDER, generated.GeneratedDocuments
native = import_module(f"{PKG}.native_foundry_tools")
PresentationDocumentParams, build_native_tools = native.PresentationDocumentParams, native.build_native_tools
MemoryRows = import_module(f"{PKG}.schedules").MemoryRows
Requester = import_module(f"{PKG}.teams_notice").Requester


HOST = "example-my.sharepoint.com"
ROOT = f"https://{HOST}/personal/agent/Documents"
VIEW = f"https://{HOST}/view"


def picture_bytes() -> bytes:
    image = io.BytesIO()
    Image.new("RGB", (36, 24), (20, 120, 70)).save(image, format="JPEG")
    return image.getvalue()


def small_office_file(app: str, *, office_picture: bytes = b"") -> bytes:
    if app == "PowerPoint":
        deck = Presentation()
        deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
        for index, heading in enumerate(("Test concept", "Trial outcomes")):
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            width, top = (12, 3) if index else (4, 1)
            slide.shapes.add_textbox(Inches(1), Inches(top), Inches(width), Inches(1)).text = heading
            if index and office_picture:
                slide.shapes.add_picture(io.BytesIO(office_picture), Inches(8), Inches(2), Inches(4))
        out = io.BytesIO()
        deck.save(out)
        return out.getvalue()
    out = io.BytesIO()
    if app == "Word":
        document = Document()
        document.add_heading("Trial report", level=0)
        document.add_heading("Results", level=1)
        document.add_paragraph("The results remain editable.")
        document.save(out)
        return out.getvalue()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr(office.PARTS[app], "<body>Example figures and notes</body>")
    return out.getvalue()


class OfficeToolsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = MemoryRows()
        self.file = None
        self.data = b""
        self.final_item = None
        self.final_data = b""
        self.bad_readback = False
        self.delayed_edit = b""
        self.delay_edit = False
        self.action_payloads = []
        self.calls = []
        self.shape = "direct"
        self.catalog = office.GENERATE, office.EDIT
        self.policy_denied = False
        self.labelled = False
        self.foreign_drive = False
        self.office_picture = b""
        self.post_link = AsyncMock(return_value="One verified deliverable was posted.")

        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(self.respond)
        client_patch = patch.object(httpx, "AsyncClient", side_effect=lambda **kw: real_client(**kw, transport=transport))
        client_patch.start()
        self.addCleanup(client_patch.stop)

        @asynccontextmanager
        async def session(token, agent, **_):
            self.assertEqual((token, agent), ("delegated", "agent"))
            async with create_task_group():
                yield self

        session_patch = patch.object(office, "verified_work_iq_session", session)
        session_patch.start()
        self.addCleanup(session_patch.stop)

    def builder(self, owner="owner", chat="dm", source="message", *, draw=None):
        documents = GeneratedDocuments(
            self.rows, AsyncMock(return_value="delegated"), requester=Requester(owner, "Owner", "owner@example.com"),
            chat=chat, source=source, agent="agent", tenant="tenant", domains={"example.com"},
        )
        return office.OfficeDocuments(documents, hosts={HOST}, post_link=self.post_link, draw=draw)

    def respond(self, request):
        path = request.url.path.removeprefix("/v1.0/me/drive")
        if request.method == "GET":
            if not path:
                return httpx.Response(200, json={"id": "drive", "owner": {"user": {"id": "agent"}}})
            if path == "/root":
                return httpx.Response(200, json={"webUrl": ROOT})
            if path == f"/root:/{FOLDER}":
                return httpx.Response(200, json={"id": "out", "name": FOLDER, "folder": {},
                                                 "parentReference": {"driveId": "drive"}})
            if self.file and path == "/root:/" + self.file["name"]:
                return httpx.Response(200, json=self.file)
            if path == "/items/office-item":
                return httpx.Response(200, json=self.file)
            if path == "/items/office-item/content":
                return httpx.Response(302, headers={"Location": f"https://{HOST}/download"})
            if path == "/items/office-item/permissions/p":
                return httpx.Response(200, json=self.permission)
            if path == "/items/finished":
                return httpx.Response(200, json=self.final_item)
            if path == "/items/finished/content":
                data = b"!" + self.final_data[1:] if self.bad_readback else self.final_data
                return httpx.Response(200, content=data)
            if request.url.host == HOST and path == "/download":
                self.assertNotIn("Authorization", request.headers)
                return httpx.Response(200, content=self.data)
        if request.method == "POST" and path in {"/items/office-item/createLink", "/items/finished/createLink"}:
            self.calls.append("createLink")
            return httpx.Response(200, json=self.permission)
        if request.method == "PUT" and path == "/items/office-item/content":
            return httpx.Response(423, json={"error": {"code": "resourceLocked"}})
        if request.method == "PUT" and path in {f"/root:/{FOLDER}/Proposal.{ext}:/content" for ext in ("pptx", "docx")}:
            self.calls.append("publish_illustration")
            self.final_data = request.content
            self.final_item = {
                "id": "finished", "name": path.rsplit("/", 2)[-2].removesuffix(":"), "file": {}, "cTag": "illustrated",
                "size": len(self.final_data), "parentReference": {"driveId": "drive", "id": "out"},
            }
            return httpx.Response(201, json={"id": "finished"})
        self.fail(f"Unexpected document request: {request.method} {path}")

    permission = {"id": "p", "link": {"type": "view", "scope": "organization", "webUrl": VIEW}}

    def change_content(self, data: bytes) -> None:
        self.data = data
        self.file.update(size=len(data), cTag="modified", eTag='"new-edition"')

    async def call_tool(self, name, args, **_):
        if name == "search_paths":
            return CallToolResult(content=[], structuredContent={
                "paths": [{"path": path, "operations": ["action"]} for path in self.catalog],
            })
        self.assertEqual(name, "do_action")
        action, body = args["actionUrl"], json.loads(args["jsonBody"])
        self.action_payloads.append((action, body))
        if self.policy_denied:
            return CallToolResult(content=[], isError=True, structuredContent={"statusCode": 403})
        if action == office.GENERATE:
            extension = next(ext for ext, app in office.EXTENSIONS.items() if app == body["appName"])
            self.data = small_office_file(body["appName"], office_picture=self.office_picture)
            self.file = {
                "id": "office-item", "name": f"Proposal{extension}", "webUrl": f"{ROOT}/Proposal{extension}",
                "cTag": "created", "eTag": '"start"', "size": len(self.data), "file": {},
                "createdDateTime": datetime.now(timezone.utc).isoformat(),
                "parentReference": {"driveId": "foreign" if self.foreign_drive else "drive"},
            }
        else:
            self.assertEqual(action, office.EDIT)
            self.assertEqual(body["artifactUrl"], self.file["webUrl"])
            if self.delay_edit:
                self.delayed_edit = self.data + b"revision"
            else:
                self.change_content(self.data + b"revision")
        part = {"type": "resource_link", "uri": self.file["webUrl"], "name": self.file["name"]}
        result = {"statusCode": 200, "data": [{"type": "text", "text": "Created"}, part]}
        if self.labelled:
            result["sensitivityLabel"] = {"name": "Restricted"}
        return CallToolResult(content=[], structuredContent=result)

    async def test_delayed_edit_is_reconciled_without_another_office_mutation(self):
        create, *_ = self.builder().tools()
        await create.handler(ToolInvocation(arguments={"filename": "Proposal.xlsx", "brief": "Before"}))
        self.delay_edit = True
        _, edit, check = self.builder(source="request-edit").tools()
        changes = ToolInvocation(arguments={"filename": "Proposal.xlsx", "changes": "Set the count to three."})
        lookup = ToolInvocation(arguments={"filename": "Proposal.xlsx"})
        with patch.object(office, "EDIT_READBACK_DELAYS", (0, 0)):
            pending = await edit.handler(changes)
        self.assertEqual(pending.result_type, "failure")
        self.assertIn("awaits verification", pending.text_result_for_llm)
        later = self.builder(source="follow-up").tools()
        self.assertEqual((await later[1].handler(changes)).result_type, "failure")
        self.assertEqual((await check.handler(lookup)).result_type, "failure")
        self.post_link.assert_awaited_once()

        self.change_content(self.delayed_edit)
        unauthorized = self.builder(owner="someone-else").tools()[2]
        self.assertEqual((await unauthorized.handler(lookup)).result_type, "failure")
        checked = await later[2].handler(lookup)
        self.assertEqual(checked.result_type, "success", checked.text_result_for_llm)
        self.assertEqual([path for path, _ in self.action_payloads], [office.GENERATE, office.EDIT])
        self.assertEqual(self.calls, ["createLink"])
        self.assertEqual(self.post_link.await_count, 2)

    async def test_work_iq_word_draft_gets_a_real_inline_image_at_the_verified_heading(self):
        image = picture_bytes()
        draw = AsyncMock(return_value=image)
        result = await self.builder(draw=draw).tools()[0].handler(ToolInvocation(arguments={
            "filename": "Proposal.docx", "brief": "Use the text under the Results heading.",
            "illustration": {"prompt": "One plant", "heading": "Results"},
        }))
        self.assertEqual(result.result_type, "success", result.text_result_for_llm)
        self.assertEqual(self.action_payloads[0][1]["appName"], "Word")
        self.assertEqual(self.calls, ["publish_illustration", "createLink"])
        draw.assert_awaited_once_with("One plant")
        draft = Document(io.BytesIO(self.data))
        final = Document(io.BytesIO(self.final_data))
        self.assertEqual(len(draft.inline_shapes), 0)
        self.assertEqual([p.text for p in final.paragraphs if p.text], [p.text for p in draft.paragraphs])
        picture_paragraph = final.paragraphs[2]
        [blip] = picture_paragraph._p.xpath(".//a:blip")
        self.assertEqual(final.part.related_parts[blip.get(qn("r:embed"))].blob, image)
        self.post_link.assert_awaited_once_with("Proposal.docx", VIEW)
        [delivered] = [row for row, _ in await self.rows.query() if row.get("permission")]
        self.assertEqual((delivered["item"], delivered["owner_id"]), ("finished", "owner"))

    async def test_requested_office_illustration_neither_uses_agent_nor_claims_image_provenance(self):
        for office_picture in (b"", picture_bytes()):
            with self.subTest(picture_present=bool(office_picture)):
                self.rows, self.office_picture = MemoryRows(), office_picture
                draw = AsyncMock()
                result = await self.builder(draw=draw).create_presentation(PresentationDocumentParams(
                    filename="Proposal.pptx", brief="Two slides on the fictional trial", slides=2, speaker_notes=False,
                    illustration={"slide": 2, "prompt": "One original green plant", "provider": "office"},
                ))
                self.assertIn("your own AI image generation", self.action_payloads[-1][1]["taskDescription"])
                if office_picture:
                    self.assertIn("does not identify how that picture was produced", result)
                    self.post_link.assert_awaited_once_with("Proposal.pptx", VIEW)
                else:
                    self.assertEqual(result.result_type, "failure")
                    self.assertIn("did not return a verifiable embedded illustration", result.text_result_for_llm)
                    self.post_link.assert_not_awaited()
                draw.assert_not_awaited()
        self.assertEqual(self.calls, ["createLink"])

    async def test_unverified_composed_bytes_are_not_shared(self):
        self.bad_readback = True
        outcome = await self.builder(draw=AsyncMock(return_value=picture_bytes())).create_presentation(
            PresentationDocumentParams(filename="Proposal.pptx", brief="Two slides", slides=2, speaker_notes=False,
                                       illustration={"slide": 2, "prompt": "One plant"}),
        )
        self.assertEqual(outcome.result_type, "failure")
        self.assertEqual(self.calls, ["publish_illustration"])
        self.post_link.assert_not_awaited()

    async def test_work_iq_denial_is_not_a_signal_to_run_the_legacy_renderer(self):
        self.policy_denied = True
        toolbox = AsyncMock()
        tools = build_native_tools(endpoint="https://foundry.example.test", model_token=AsyncMock(),
                                   publish_document=AsyncMock(), toolbox_run=toolbox,
                                   office_presentation=self.builder().create_presentation)
        result = await next(t for t in tools if t.name == "create_powerpoint_document").handler(ToolInvocation(
            arguments={"filename": "Proposal.pptx", "brief": "Two synthetic slides", "slides": 2, "speaker_notes": False},
        ))
        self.assertEqual(result.result_type, "failure")
        self.assertIn("403", result.text_result_for_llm)
        self.assertEqual([path for path, _ in self.action_payloads], [office.GENERATE])
        toolbox.assert_not_awaited()
        self.post_link.assert_not_awaited()
