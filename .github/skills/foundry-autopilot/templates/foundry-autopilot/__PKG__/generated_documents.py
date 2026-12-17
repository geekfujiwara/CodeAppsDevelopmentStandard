"""Attribute generated OneDrive files to their authenticated Teams requester."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from azure.ai.agentserver.core.storage import FoundryStorageError
from copilot import define_tool
from copilot.tools import ToolResult
from pydantic import Field

from .calendar_writes import CalendarWriteBlocked
from .daily_report import resolve_colleague
from .file_delivery import (
    FILES_READ_WRITE, GRAPH_BASE, MAX_BYTES, StoredFileLinkParams, TokenProvider,
    create_view_permission, find_own_file, save_file, verify_view_link,
)
from .meeting_graph import MeetingGraph
from .owner_sharing import RemoteSharingRows
from .private_transport import private_transport
from .schedules import Conflict, Rows
from .semantic_intent import authorize_write
from .teams_notice import Requester
from .work_iq_tools import WORK_IQ_SCOPE, WorkIQFailure

logger = logging.getLogger(__name__)
FOLDER = "Generated Deliverables"
STORE = "teammate-generated-documents"
OP_TYPE = "generated_document_op"
SHARE_TOOL = "share_generated_document"


class RemoteDocumentRows(RemoteSharingRows):
    op_type = OP_TYPE
    op_session = "generated-documents-admin"


class DocumentDeliveryError(ValueError):
    """A safe, stage-specific reason without private URLs or identifiers."""


class ShareDocumentParams(StoredFileLinkParams):
    recipient: str = Field(min_length=1, max_length=160, description="One named internal recipient authorized by the requester.")


def _key(kind: str, *parts: str) -> str:
    return kind + "-" + hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class GeneratedDocuments:
    def __init__(
        self, rows: Rows, token: TokenProvider, *, requester: Requester, chat: str, source: str,
        agent: str, tenant: str, domains: set[str],
    ) -> None:
        self.rows, self.token = rows, token
        self.requester, self.chat, self.source = requester, chat, source
        self.agent, self.tenant, self.domains = agent, tenant, domains

    async def _drive(self, client: httpx.AsyncClient, headers: dict[str, str]) -> str:
        response = await client.get(f"{GRAPH_BASE}/me/drive", headers=headers)
        response.raise_for_status()
        drive = response.json()
        if not drive.get("id") or ((drive.get("owner") or {}).get("user") or {}).get("id") != self.agent:
            raise DocumentDeliveryError("The hired agent's OneDrive could not be verified.")
        return drive["id"]

    async def _headers(self) -> dict[str, str]:
        token = await self.token(FILES_READ_WRITE)
        if not token:
            raise DocumentDeliveryError("The hired agent has no delegated OneDrive access.")
        return {"Authorization": f"Bearer {token}"}

    @staticmethod
    async def _folder(client, headers: dict[str, str], drive: str, *, create: bool) -> str | None:
        url = f"{GRAPH_BASE}/me/drive/root:/{quote(FOLDER, safe='')}"
        response = await client.get(url, headers=headers)
        if response.status_code == 404:
            if not create:
                return None
            added = await client.post(f"{GRAPH_BASE}/me/drive/root/children", headers=headers, json={
                "name": FOLDER, "folder": {}, "@microsoft.graph.conflictBehavior": "fail",
            })
            if added.status_code != 409:
                added.raise_for_status()
            response = await client.get(url, headers=headers)
        response.raise_for_status()
        folder = response.json()
        if (not folder.get("id") or folder.get("name") != FOLDER or not isinstance(folder.get("folder"), dict)
                or folder.get("remoteItem") or (folder.get("parentReference") or {}).get("driveId") != drive):
            raise DocumentDeliveryError("The deliverables folder in the hired agent's OneDrive could not be verified.")
        return folder["id"]

    async def save(
        self, filename: str, data: bytes, *,
        read_back: Callable[[httpx.AsyncClient, dict[str, str], dict], Awaitable[bytes]] | None = None,
    ) -> tuple[str, str]:
        if (not self.requester.id or not self.chat or not self.source
                or not re.fullmatch(r'[^<>:*?"|/\\\[\]\x00-\x1f]{1,120}', filename)
                or filename.strip(" .") != filename or not 0 < len(data) <= MAX_BYTES):
            raise DocumentDeliveryError("A verified requester, safe filename and nonempty file within the size limit are required.")
        stage = "OneDrive preflight; no file upload attempted"
        try:
            async with private_transport(), httpx.AsyncClient(timeout=90, follow_redirects=False) as client:
                headers = await self._headers()
                drive = await self._drive(client, headers)
                folder = await self._folder(client, headers, drive, create=True)
                stage = "durable file reservation; no file upload attempted"
                source = _key("upload", drive, self.requester.id, self.chat, self.source, filename.casefold())
                await self.rows.create(source, {"state": "reserved", "owner_id": self.requester.id})
                stage = "file upload; the outcome is unconfirmed"
                uploaded = await save_file(client, headers, quote(f"{FOLDER}/{filename}", safe="/"), data)
                item = await find_own_file(client, headers, drive_id=drive, item_id=uploaded["id"])
                parent = item.get("parentReference") or {}
                if (parent.get("driveId") != drive or parent.get("id") != folder
                        or not item.get("cTag") or not item.get("name") or item.get("size") != len(data)):
                    raise DocumentDeliveryError("OneDrive did not confirm the stored file, version and size. Do not upload again.")
                stage = "file byte verification after upload; no link was issued"
                if read_back is not None and await read_back(client, headers, item) != data:
                    raise DocumentDeliveryError("OneDrive did not read back the exact uploaded bytes. No link was issued.")
                stage = "requester attribution after upload; no link was issued"
                record, etag = await self.register_saved_item(drive, item)
                stage = "organization view link after save; no link was delivered"
                return await self.issue_registered_link(client, headers, record, etag)
        except Conflict as error:
            raise DocumentDeliveryError("A write for this file was already reserved. Check its result; do not upload again.") from error
        except DocumentDeliveryError:
            raise
        except (httpx.HTTPError, FoundryStorageError, RuntimeError, ValueError, KeyError) as error:
            status = getattr(getattr(error, "response", None), "status_code", None)
            logger.warning("Generated document operation stopped: stage=%s status=%s error=%s",
                           stage, status, type(error).__name__)
            detail = f" (HTTP {status})" if status else ""
            raise DocumentDeliveryError(f"Could not confirm {stage}{detail}. Do not bypass policy or repeat an uncertain write.") from error

    async def register_saved_item(self, drive: str, item: dict) -> tuple[dict, str]:
        record = {
            "owner_id": self.requester.id, "chat": self.chat, "source": self.source,
            "drive": drive, "item": item["id"], "name": item["name"], "ctag": item["cTag"],
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        key = _key("file", drive, item["id"])
        await self.rows.create(key, record)
        found = await self.rows.get(key)
        if found is None or found[0] != record or not found[1] or found[1] == "*":
            raise DocumentDeliveryError("The file was saved, but its requester record was not verified. No link was issued.")
        return record, found[1]

    async def issue_registered_link(self, client, headers: dict[str, str], record: dict, etag: str) -> tuple[str, str]:
        permission = await create_view_permission(client, headers, record["item"], "organization")
        url = verify_view_link(permission, "organization")
        if not permission.get("id"):
            raise DocumentDeliveryError("The file was saved but the organization link ID was not verified.")
        key = _key("file", record["drive"], record["item"])
        await self.rows.put(key, {**record, "permission": permission["id"]}, etag)
        await self.rows.put(self._name_key(record["drive"], record["name"]), {"item": record["item"]})
        logger.info("Generated OneDrive deliverable saved and linked to its requester")
        return record["name"], url

    async def owned_edit_target(self, client, headers: dict[str, str], drive: str,
                                filename: str) -> tuple[dict, dict, str]:
        found = await self.rows.get(self._name_key(drive, filename))
        if found is None:
            raise DocumentDeliveryError("No matching deliverable was verified in this requester's conversation.")
        item = await find_own_file(client, headers, drive_id=drive, item_id=found[0]["item"])
        entry = await self.rows.get(_key("file", drive, item["id"]))
        if not entry or not entry[1] or entry[1] == "*":
            raise DocumentDeliveryError("The document's requester record could not be verified.")
        record, etag = entry
        if (record.get("owner_id") != self.requester.id or record.get("chat") != self.chat
                or record.get("name") != item.get("name")):
            raise DocumentDeliveryError("This file is not the requester's recorded deliverable. No edit was made.")
        return item, record, etag

    async def update_registered_version(self, record: dict, etag: str, item: dict) -> None:
        if (record["item"] != item.get("id") or not item.get("cTag") or item["cTag"] == record["ctag"]
                or item.get("name") != record["name"]):
            raise DocumentDeliveryError("A new version of the same OneDrive file could not be verified. Do not repeat the edit.")
        key = _key("file", record["drive"], record["item"])
        await self.rows.put(key, {**record, "ctag": item["cTag"]}, etag)

    async def _record(self, item: dict) -> dict | None:
        drive = item["parentReference"]["driveId"]
        found = await self.rows.get(_key("file", drive, item["id"]))
        return found[0] if found else None

    def _name_key(self, drive: str, filename: str) -> str:
        return _key("filename", drive, self.requester.id, self.chat, filename.strip().casefold())

    async def _verified_link(self, client, headers: dict[str, str], item: dict, record: dict | None) -> str:
        if (not record or record["owner_id"] != self.requester.id or record["chat"] != self.chat
                or record["ctag"] != item.get("cTag") or record["name"] != item.get("name")
                or not record.get("permission")):
            raise DocumentDeliveryError("No matching deliverable and link were verified for this requester and version.")
        response = await client.get(
            f"{GRAPH_BASE}/me/drive/items/{quote(item['id'], safe='')}/permissions/{quote(record['permission'], safe='')}",
            headers=headers,
        )
        response.raise_for_status()
        permission = response.json()
        if permission.get("id") != record["permission"]:
            raise DocumentDeliveryError("The original organization view link could not be verified.")
        return verify_view_link(permission, "organization")

    async def guarded_link(self, client, headers: dict[str, str], item: dict) -> str | None:
        record = await self._record(item)
        parent = item["parentReference"]
        if record:
            fresh = await find_own_file(client, headers, drive_id=parent["driveId"], item_id=item["id"])
            return await self._verified_link(client, headers, fresh, record)
        if not parent.get("id") or parent["id"] == await self._folder(client, headers, parent["driveId"], create=False):
            raise DocumentDeliveryError("The saved file has no verified requester record; no link was issued.")
        return None  # An existing, non-generated file stays on the legacy owner-authorized path.

    def share_tool(self):
        async def handler(params: ShareDocumentParams, _invocation) -> str | ToolResult:
            try:
                async with private_transport(), httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
                    headers = await self._headers()
                    drive = await self._drive(client, headers)
                    if bool(params.filename.strip()) == bool(params.item_id.strip()):
                        raise DocumentDeliveryError("Specify the exact delivered filename or one verified item ID.")
                    item_id = params.item_id
                    if params.filename:
                        found = await self.rows.get(self._name_key(drive, params.filename))
                        if found is None:
                            raise DocumentDeliveryError("No matching deliverable was verified in this requester's conversation.")
                        item_id = found[0]["item"]
                    item = await find_own_file(client, headers, drive_id=drive, item_id=item_id)
                    record = await self._record(item)
                    url = await self._verified_link(client, headers, item, record)
                    if not await authorize_write(SHARE_TOOL, {"filename": item["name"], "recipient": params.recipient}):
                        raise DocumentDeliveryError("The current requester did not approve this exact file and recipient.")
                    work_iq = await self.token(WORK_IQ_SCOPE)
                    if not work_iq:
                        raise DocumentDeliveryError("Work IQ delegated Teams access is unavailable.")
                    teams = MeetingGraph(client, self.agent, self.tenant, work_iq)
                    await teams.verify_chat(self.chat, self.requester.id)
                    target = await resolve_colleague(teams, self.domains, self.requester, params.recipient)
                    if target is None:
                        raise DocumentDeliveryError("The approved recipient did not resolve to one internal person.")
                    participant, name = target
                    key = _key("share", drive, item["id"], item["cTag"], participant)

                    async def reserve_post(chat: str) -> None:
                        fresh = await find_own_file(client, headers, drive_id=drive, item_id=item["id"])
                        current_link = await self._verified_link(client, headers, fresh, await self._record(fresh))
                        if current_link != url:
                            raise DocumentDeliveryError("The approved file link changed. No message was sent.")
                        await self.rows.create(key, {"state": "sending", "owner_id": self.requester.id,
                                                     "recipient": participant, "chat": chat})

                    body = f"{self.requester.name}さんの承認で資料をお届けします。組織内の閲覧リンクです。"
                    chat, sent, _ = await teams.ask({"participant": participant}, body, before_post=reserve_post,
                                                    link=(item["name"], url))
                    await self.rows.put(key, {"state": "delivered", "owner_id": self.requester.id, "recipient": participant,
                                              "chat": chat, "message": sent})
                return f"{name}さんとの確認済み Teams 1対1に資料の閲覧リンクを送りました。"
            except (Conflict, CalendarWriteBlocked, WorkIQFailure, httpx.HTTPError, FoundryStorageError,
                    RuntimeError, ValueError, KeyError) as error:
                logger.warning("Generated document share not confirmed (%s)", type(error).__name__)
                detail = str(error) if isinstance(error, DocumentDeliveryError) else (
                    "The share could not be verified. Do not resend or use another route."
                )
                return ToolResult(text_result_for_llm=detail, result_type="failure", error="document-share-unconfirmed")

        return define_tool(
            SHARE_TOOL,
            description="Send a generated OneDrive file's existing view link to one internal colleague in Teams. "
                        "Only the original requester in the originating 1:1 can approve the exact file and person. "
                        "Use its exact delivered filename or verified item ID. Never use another tool to bypass a refusal.",
            handler=handler, params_type=ShareDocumentParams, skip_permission=True,
        )
