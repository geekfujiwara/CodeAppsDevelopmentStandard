"""Deliver an owner-approved Microsoft 365 link without copying or bypassing file ACLs."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
import httpx2
from azure.ai.agentserver.core.storage import FoundryStorageError
from azure.core.exceptions import AzureError
from mcp.shared.exceptions import MCPError

from .calendar_writes import CalendarWriteBlocked
from .meeting_graph import MeetingGraph
from .outbound_formatting import teams_text_body
from .private_transport import private_transport
from .schedules import FOUNDRY_SCOPE, Conflict, RemoteSchedules, Rows, StateStoreRows
from .teams_notice import GRAPH_BASE, Requester, verify_private_agent_chat
from .work_iq_tools import (
    DIRECTORY_FIELDS,
    WORK_IQ_SCOPE,
    WorkIQFailure,
    directory_people,
    exact_manager,
    graph_directory_pages,
    people_search_path,
    search_internal_people,
)

logger = logging.getLogger(__name__)
STORE = "teammate-owner-sharing-v1"
OP_TYPE = "owner_sharing_op"
OP_SESSION = "owner-sharing-admin"
DEFAULT_SHARE_CONFIRMATION = "共有してもいいですか？よかったらOKとか良いよって言ってくださいね☺️"
_REQUEST = re.compile(r"(?:共有依頼|request share)\s+(https://\S+)", re.I)
_REQUEST_BY_OWNER = re.compile(
    r'(?:共有依頼|request share)\s+(?:"([^"\r\n]{1,80})"|\'([^\'\r\n]{1,80})\'|([^\s"\']+@[^\s"\']+))\s+(.{1,300})',
    re.I,
)
_DECIDE = re.compile(
    r"(共有承認|共有拒否|approve share|deny share)\s+(s-[a-f0-9]{32})(?:\s+(https://\S+))?",
    re.I,
)
_COMMAND = re.compile(r"^(?:共有依頼|共有承認|共有拒否|request share|approve share|deny share)(?:\s|$)", re.I)
_URL_IN_TEXT = re.compile(r"https://[^\s<>\"')\]」』]+", re.I)
_SHARE_DESIRE = re.compile(
    r"共有|シェア|見たい|見せて|見せてもら|もらえ|ほしい|欲しい|開きたい|読みたい|アクセス|閲覧|送って|渡して|お願い|\bshare\b|\baccess\b",
    re.I,
)
_SHARE_NEGATIVE = re.compile(r"共有しない|共有しないで|見せないで|送らないで|渡さないで", re.I)
_NATURAL_NAMED_REQUEST = re.compile(
    r"(?P<owner>[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|[A-Za-z][A-Za-z .'-]{1,40}|[^\s「」『』、。！？]{2,24}?)"
    r"(?:さん|氏|様)?(?:が作った|の作成した|の持っている|の)?\s*[「『](?P<label>[^「」『』\r\n]{2,140})[」』].{0,40}?"
    r"(?:共有|見たい|見せて|もらえ|ほしい|欲しい|送って|お願い)",
    re.I,
)
_NATURAL_APPROVE = re.compile(
    r"^\s*(?:OK|ＯＫ|おっけー|オッケー|いいよ|良いよ|よいよ|いいですよ|良いですよ|はい|うん|ええ|"
    r"どうぞ|大丈夫(?:です)?|了解(?:です)?|りょうかい|お願い(?:します)?|よろしく(?:お願いします)?|"
    r"共有して(?:あげて|ください|いいよ|OK)?|渡して(?:あげて|ください)?|送って(?:あげて|ください)?|"
    r"許可(?:します)?|承認(?:します)?|yes|sure|okay|go ahead)"
    r"(?:[！!。、\s✨☺️😊👍🙏📎ー〜~]|(?:共有して|渡して|送って)(?:あげて|ね|ください)?)*(?:https://\S+)?\s*$",
    re.I,
)
_NATURAL_DENY = re.compile(
    r"^\s*(?:今回は)?(?:見送り(?:で|ます)?|見送って(?:ください)?|ダメ|だめ|やめて(?:おいて)?|"
    r"共有しないで(?:ください)?|共有しない|拒否(?:します)?|NG|難しい(?:です)?|今はちょっと|no|deny)"
    r"[！!。、\s🙏💦ー〜~]*$",
    re.I,
)
_HOST = re.compile(r"([a-z0-9-]+?)(-my)?\.sharepoint\.com")
_SELECT = "id,name,file,webUrl,cTag,parentReference,createdBy"
FAILURES = (
    AzureError, FoundryStorageError, httpx.HTTPError, httpx2.HTTPError,
    MCPError, Conflict, KeyError, TypeError, ValueError, RuntimeError,
)


def is_sharing_command(text: str) -> bool:
    return bool(_COMMAND.match(text.strip()))


def extract_natural_share_request(text: str, document_hosts: frozenset[str]) -> tuple[str, str, str] | None:
    """Return ('url', url, '') or ('owner', owner_query, label) when *text* naturally asks for file sharing."""
    stripped = (text or "").strip()
    if not stripped or _SHARE_NEGATIVE.search(stripped):
        return None
    if match := _REQUEST.fullmatch(stripped):
        return ("url", match[1], "")
    if match := _REQUEST_BY_OWNER.fullmatch(stripped):
        owner_q = match[1] or match[2] or match[3]
        return ("owner", owner_q, match[4])
    without_urls = _URL_IN_TEXT.sub(" ", stripped)
    if _SHARE_DESIRE.search(without_urls):
        for raw_url in _URL_IN_TEXT.findall(stripped):
            cleaned = raw_url.rstrip(".,;:")
            host = urlsplit(cleaned).netloc.lower()
            if host and (not document_hosts or host in document_hosts):
                return ("url", cleaned, "")
    if named := _NATURAL_NAMED_REQUEST.search(stripped):
        return ("owner", named.group("owner").strip(), named.group("label").strip())
    return None


def parse_natural_share_decision(text: str) -> tuple[bool, str] | None:
    """Return (approve, optional_supplied_url) when *text* is a natural owner approval or denial."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    if _NATURAL_DENY.match(stripped):
        return (False, "")
    urls = [u.rstrip(".,;:") for u in _URL_IN_TEXT.findall(stripped)]
    without_urls = _URL_IN_TEXT.sub("", stripped).strip()
    if _NATURAL_APPROVE.match(stripped) or (urls and (not without_urls or _NATURAL_APPROVE.match(without_urls))):
        return (True, urls[0] if urls else "")
    return None


def expand_document_hosts(raw: str) -> frozenset[str]:
    configured = [h.strip().lower() for h in raw.split(",") if h.strip()]
    if not configured or not all(_HOST.fullmatch(h) for h in configured):
        return frozenset()
    expanded: set[str] = set()
    for host in configured:
        match = _HOST.fullmatch(host)
        assert match is not None
        prefix = match.group(1)
        expanded.add(f"{prefix}.sharepoint.com")
        expanded.add(f"{prefix}-my.sharepoint.com")
    return frozenset(expanded)


def _guid(value: str) -> str:
    if not isinstance(value, str) or not (identity := UUID(value)).int:
        raise ValueError("A nonempty directory identity is required.")
    return str(identity)


def _id_segment(value: str) -> str:
    if not isinstance(value, str) or value in {"", ".", ".."}:
        raise ValueError("A nonempty resource ID is required.")
    return quote(value, safe="")


async def handle_op(rows: Rows, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    args = body.get("args")
    op = body.get("op")
    if not isinstance(args, dict) or not isinstance(args.get("key"), str) or not args["key"]:
        return {"error": "sharing key is required"}, 400
    key = args["key"]
    try:
        if op == "create":
            value = args.get("value")
            if not isinstance(value, dict):
                return {"error": "sharing row must be an object"}, 400
            await rows.create(key, value)
            return {"ok": True}, 200
        if op == "get":
            found = await rows.get(key)
            return {"found": list(found) if found is not None else None}, 200
        if op == "put":
            value = args.get("value")
            etag = args.get("etag")
            if not isinstance(value, dict) or (etag is not None and not isinstance(etag, str)):
                return {"error": "invalid sharing update"}, 400
            await rows.put(key, value, etag)
            return {"ok": True}, 200
    except Conflict:
        return {"error": "conflict", "error_kind": "conflict"}, 409
    except (ValueError, TypeError, FoundryStorageError) as error:
        logger.warning("Owner sharing store operation failed op=%s error=%s", op, type(error).__name__)
        return {"error": "storage error"}, 502
    return {"error": "unknown sharing operation"}, 400


class RemoteSharingRows(RemoteSchedules):
    """Cross-session sharing ledger backed by the canonical Invocations state store."""

    async def _call_store(self, op: str, **args: Any) -> dict[str, Any]:
        response = await self._post(OP_SESSION, {"type": OP_TYPE, "op": op, "args": args}, 60)
        if response.status_code == 409:
            payload = response.json() if response.content else {}
            if payload.get("error_kind") == "conflict":
                raise Conflict(str(args.get("key") or ""))
        if response.status_code >= 400:
            raise RuntimeError(f"Sharing store {op} failed with HTTP {response.status_code}.")
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError("Sharing store returned an invalid payload.")
        return data

    async def create(self, key: str, value: dict[str, Any]) -> None:
        await self._call_store("create", key=key, value=value)

    async def put(self, key: str, value: dict[str, Any], etag: str | None = None) -> None:
        await self._call_store("put", key=key, value=value, etag=etag)

    async def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        found = (await self._call_store("get", key=key)).get("found")
        if found is None:
            return None
        if not isinstance(found, list) or len(found) != 2 or not isinstance(found[0], dict) or not isinstance(found[1], str):
            raise RuntimeError("Sharing store returned an invalid item tuple.")
        return found[0], found[1]

    async def delete(self, key: str) -> None:
        raise NotImplementedError

    async def query(self, *, owner_id: str | None = None, due_before: str | None = None) -> list[tuple[dict[str, Any], str]]:
        raise NotImplementedError

    async def close(self) -> None:
        pass


class OwnerSharing:
    def __init__(self, rows: Rows, client, graph_token: str, work_iq_token: str | None,
                 agent: str, tenant: str, *, document_hosts: frozenset[str], graph_teams: bool = False,
                 share_confirmation_phrase: str = DEFAULT_SHARE_CONFIRMATION) -> None:
        self.rows = rows
        self.client = client
        self.graph_token = graph_token
        self.headers = {"Authorization": f"Bearer {graph_token}"}
        self.agent = _guid(agent)
        self.tenant = _guid(tenant)
        self.document_hosts = document_hosts
        self.work_iq = MeetingGraph(client, self.agent, self.tenant, work_iq_token) if work_iq_token else None
        self.graph_teams = graph_teams
        self.share_confirmation_phrase = share_confirmation_phrase.strip() or DEFAULT_SHARE_CONFIRMATION

    async def _get(self, path: str, select: str = "") -> dict:
        response = await self.client.get(
            GRAPH_BASE + path, headers=self.headers, params={"$select": select} if select else None,
        )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("Microsoft Graph returned an invalid result.")
        return body

    async def _write_teams(self, path: str, body: dict) -> dict:
        if not self.graph_teams:
            if self.work_iq is None:
                raise ValueError("The hired agent's delegated Work IQ token is unavailable.")
            try:
                return await self.work_iq.work_iq_entity("create_entity", "parentUrl", path, body, 201)
            except CalendarWriteBlocked as error:
                if error.code not in {"workiq-http-405", "workiq-http-501"}:
                    raise
        response = await self.client.post(GRAPH_BASE + path, headers=self.headers, json=body)
        response.raise_for_status()
        data = response.json()
        if response.status_code != 201 or not isinstance(data, dict):
            raise ValueError("Teams did not confirm the write.")
        return data

    async def _private_chat(self, chat: str, user: str) -> None:
        members = await verify_private_agent_chat(self.client, self.graph_token, chat, user, self.agent)
        if any(
            str(m.get("tenantId") or "").casefold() != self.tenant or
            not isinstance(m.get("roles"), list) or not set(m["roles"]) <= {"owner", "member"}
            for m in members
        ):
            raise ValueError("Both Teams participants must be verified members of the agent tenant.")

    async def _post(self, chat: str, text: str, *, link: str = "") -> str:
        body = teams_text_body(text)
        if link:
            paragraphs = "".join(f"<p>{escape(part)}</p>" for part in text.split("\n\n"))
            body = {"contentType": "html", "content": (
                paragraphs +
                f'<p><a href="{escape(link, quote=True)}">対象資料を開く</a></p>'
            )}
        message = await self._write_teams(f"/chats/{_id_segment(chat)}/messages", {"body": body})
        sender = ((message.get("from") or {}).get("user") or {}).get("id")
        if not isinstance(message.get("id"), str) or not message["id"] or sender != self.agent:
            raise ValueError("Teams did not confirm posting as the hired agent.")
        return message["id"]

    async def _permissions(self, drive: str, item: str) -> list[dict]:
        path = f"/drives/{_id_segment(drive)}/items/{_id_segment(item)}"
        result = await self._get(f"{path}/permissions")
        values = result.get("value")
        if (not isinstance(values, list) or result.get("@odata.nextLink")
                or not all(isinstance(p, dict) for p in values)):
            raise ValueError("Could not verify the complete permission read-back.")
        return values

    @staticmethod
    def _permission_users(permission: dict) -> set[str]:
        entries: list[Any] = []
        for field in ("grantedToV2", "grantedTo", "grantedToIdentitiesV2", "grantedToIdentities"):
            raw = permission.get(field)
            if isinstance(raw, dict):
                entries.append(raw)
            elif isinstance(raw, list):
                entries.extend(item for item in raw if isinstance(item, dict))
        users = {
            str((entry.get("user") or {}).get("id") or "").casefold()
            for entry in entries
            if isinstance(entry.get("user"), dict)
        }
        users.discard("")
        return users

    @classmethod
    def _direct_permission(cls, permission: dict, user: str, roles: set[str]) -> bool:
        perm_roles = {str(r).casefold() for r in (permission.get("roles") or []) if isinstance(r, str)}
        return (
            bool(perm_roles & roles) and not permission.get("link")
            and not permission.get("inheritedFrom")
            and user.casefold() in cls._permission_users(permission)
        )

    @classmethod
    def _has_user_role(cls, permissions: list[dict], user: str, roles: set[str]) -> bool:
        target = user.casefold()
        for perm in permissions:
            perm_roles = {str(r).casefold() for r in (perm.get("roles") or []) if isinstance(r, str)}
            if perm_roles & roles and not perm.get("link") and target in cls._permission_users(perm):
                return True
        return False

    async def _file(self, drive: str, item: str) -> tuple[dict, str, list[dict], str]:
        drive_path = f"/drives/{_id_segment(drive)}"
        info = await self._get(drive_path, "id,driveType,owner")
        result = await self._get(f"{drive_path}/items/{_id_segment(item)}", _SELECT)
        owner = _guid(((result.get("createdBy") or {}).get("user") or {}).get("id", ""))
        drive_type = str(info.get("driveType") or "")
        if (
            info.get("id") != drive or drive_type not in {"business", "documentLibrary"}
            or result.get("id") != item or (result.get("parentReference") or {}).get("driveId") != drive
            or not isinstance(result.get("file"), dict)
            or not isinstance(result.get("cTag"), str) or not result["cTag"]
        ):
            raise ValueError("An exact business file and content version are required.")
        permissions = await self._permissions(drive, item)
        drive_owner = str(((info.get("owner") or {}).get("user") or {}).get("id") or "").casefold()
        has_authority = (
            (drive_type == "business" and drive_owner == owner.casefold())
            or self._has_user_role(permissions, owner, {"owner", "write"})
        )
        if not has_authority:
            raise ValueError("The file creator's sharing authority could not be confirmed.")
        return result, owner, permissions, drive_type

    def _validate_doc_url(self, url: str) -> Any:
        parts = urlsplit(url)
        if (len(url) > 2048 or parts.scheme != "https" or parts.netloc.lower() not in self.document_hosts
                or not parts.path.strip("/") or parts.fragment or "\\" in url):
            raise ValueError("Only file links on configured Microsoft 365 hosts are supported.")
        return parts

    async def _resolve_owner_directory(self, owner_query: str) -> str:
        clean = owner_query.strip()
        if not clean or len(clean) > 80:
            raise ValueError("Specify the exact email or full name of one internal owner.")
        if self.work_iq is not None and not self.graph_teams:
            try:
                people = await search_internal_people(
                    self.work_iq.work_iq_token, self.agent, clean, 25, require_complete=True,
                )
                return _guid(exact_manager(people, clean)["id"])
            except WorkIQFailure as error:
                if error.code not in {"people-workiq-unsupported", "reports-workiq-unsupported"}:
                    raise ValueError(error.code) from None
        rows = await graph_directory_pages(self.client, self.graph_token, people_search_path(clean, 25))
        return _guid(exact_manager(directory_people({"value": rows}, strict=True), clean)["id"])

    @staticmethod
    def _owner_index_key(owner: str) -> str:
        return f"owner-pending-{owner.casefold()}"

    async def _add_owner_pending(self, owner: str, key: str) -> None:
        idx_key = self._owner_index_key(owner)
        for _ in range(3):
            found = await self.rows.get(idx_key)
            if found is None:
                try:
                    await self.rows.create(idx_key, {"keys": [key]})
                    return
                except Conflict:
                    continue
            doc, etag = found
            existing = [k for k in (doc.get("keys") or []) if isinstance(k, str) and k != key]
            try:
                await self.rows.put(idx_key, {"keys": [key, *existing[:19]]}, etag)
                return
            except Conflict:
                continue

    async def latest_pending_for_owner(self, owner: str, chat: str, now: datetime) -> tuple[str, dict] | None:
        idx_key = self._owner_index_key(owner)
        found = await self.rows.get(idx_key)
        if found is None:
            return None
        for key in (found[0].get("keys") or []):
            if not isinstance(key, str):
                continue
            item = await self.rows.get(key)
            if item is None:
                continue
            row, _ = item
            if (
                row.get("state") == "pending"
                and str(row.get("owner") or "").casefold() == owner.casefold()
                and row.get("owner_chat") == chat
                and now < datetime.fromisoformat(row["expires"])
            ):
                return key, row
        return None

    async def latest_pending_key_for_owner(self, owner: str, chat: str, now: datetime) -> str | None:
        hit = await self.latest_pending_for_owner(owner, chat, now)
        return hit[0] if hit else None

    async def _is_replying_to_share_notice(self, chat: str, notice_id: str, raw_text: str) -> bool:
        """Ensure generic 'いいよ'/'OK' in the owner's DM applies to the share prompt, not a newer unrelated topic."""
        if re.search(r"共有|見送り|見送っ", raw_text) or _URL_IN_TEXT.search(raw_text):
            return True
        try:
            resp = await self.client.get(
                f"{GRAPH_BASE}/chats/{_id_segment(chat)}/messages",
                headers=self.headers,
                params={"$top": 6},
            )
            if resp.status_code != 200:
                return True
            messages = resp.json().get("value") or []
            agent_msgs = [
                m for m in messages
                if str(((m.get("from") or {}).get("user") or {}).get("id") or "").casefold() == self.agent.casefold()
            ]
            if not agent_msgs:
                return True
            latest_agent = agent_msgs[0]
            if notice_id and str(latest_agent.get("id") or "") == notice_id:
                return True
            latest_body = str((latest_agent.get("body") or {}).get("content") or "")
            return "の共有をお願いされ" in latest_body or "共有してもいいですか" in latest_body
        except httpx.HTTPError:
            return True

    async def _notify_owner_and_persist(self, key: str, row: dict, owner: str, notice: str, *, link: str = "") -> str:
        try:
            await self.rows.create(key, row)
        except Conflict:
            logger.info("Ignored duplicate owner sharing request")
            return "同じ資料への確認をすでにお送りして返事をお待ちしています☺️（24時間有効・再送はしていません）"
        owner_chat_id = ""
        existing_chats = await self.client.get(
            f"{GRAPH_BASE}/me/chats",
            headers=self.headers,
            params={"$filter": "chatType eq 'oneOnOne'", "$expand": "members", "$top": 50},
        )
        if existing_chats.status_code == 200:
            wanted = {self.agent.casefold(), owner.casefold()}
            for ch in (existing_chats.json().get("value") or []):
                m_ids = {str(m.get("userId") or "").casefold() for m in (ch.get("members") or [])}
                if ch.get("chatType") == "oneOnOne" and m_ids == wanted and ch.get("id"):
                    owner_chat_id = str(ch["id"])
                    break
        if not owner_chat_id:
            owner_chat = await self._write_teams("/chats", {
                "chatType": "oneOnOne",
                "members": [{
                    "@odata.type": "#microsoft.graph.aadUserConversationMember",
                    "roles": ["owner"], "user@odata.bind": f"{GRAPH_BASE}/users('{user}')",
                } for user in (self.agent, owner)],
            })
            owner_chat_id = owner_chat["id"]
        await self._private_chat(owner_chat_id, owner)
        message = await self._post(owner_chat_id, notice, link=link)
        persisted = await self.rows.get(key)
        if persisted is None or persisted[0] != row or not persisted[1] or persisted[1] == "*":
            raise ValueError("Could not verify the stored sharing request after posting.")
        await self.rows.put(key, {**row, "owner_chat": owner_chat_id, "notice": message, "state": "pending"}, persisted[1])
        await self._add_owner_pending(owner, key)
        return "資料の持ち主の方に共有してもいいか聞いてみますね☺️ 承認されるまで資料は共有しませんので、お返事を少しお待ちください！"

    async def request(self, url: str, requester: Requester, chat: str, now: datetime) -> str:
        parts = self._validate_doc_url(url)
        await self._private_chat(chat, requester.id)
        share = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        try:
            identity = await self._get(f"/shares/{share}/driveItem", "id,parentReference")
        except httpx.HTTPStatusError as error:
            if error.response is not None and error.response.status_code in {403, 404}:
                return (
                    "そのリンクはまだ私が参照できない設定のため、持ち主の方を特定できませんでした🙏 "
                    "「〇〇さんの『資料名』を共有してほしい」のように持ち主のお名前かメールアドレスと資料名を教えてもらえれば、ご本人に確認しますね☺️"
                )
            raise
        drive, item = identity["parentReference"]["driveId"], identity["id"]
        file, owner, _, drive_type = await self._file(drive, item)
        canonical = urlsplit(file["webUrl"])
        if (
            canonical.scheme != "https" or canonical.netloc.lower() not in self.document_hosts
            or not canonical.path.strip("/") or owner.casefold() in {requester.id.casefold(), self.agent.casefold()}
        ):
            raise ValueError("The link and file owner could not be confirmed.")
        key = "s-" + hashlib.sha256(
            json.dumps([drive, item, file["cTag"], owner, requester.id, chat]).encode()
        ).hexdigest()[:32]
        row = {
            "owner": owner, "requester": requester.id, "requester_chat": chat,
            "drive": drive, "item": item, "drive_type": drive_type,
            "ctag": file["cTag"], "host": canonical.netloc.lower(),
            "expires": (now + timedelta(hours=24)).isoformat(), "state": "notifying",
        }
        name = " ".join(file["name"].split())[:200]
        person_name = " ".join((requester.name or "").split())[:100]
        person_email = " ".join(requester.email.split())[:254]
        person_display = f"{person_name}（{person_email}）" if person_name and person_name != person_email else person_email
        notice = (
            f"お疲れさまです！{person_display} さんから「{name}」の共有をお願いされたのですが、"
            f"{self.share_confirmation_phrase}\n\n"
            "（元の資料でこの方が閲覧できるようになっていればそのままお届けできます📎 "
            "特定ユーザー向けの共有リンクを添えて返してもらっても大丈夫です！難しければ「見送りで」と教えてくださいね）"
        )
        return await self._notify_owner_and_persist(key, row, owner, notice, link=file["webUrl"])

    async def request_by_owner(self, owner_query: str, label: str, requester: Requester, chat: str, now: datetime) -> str:
        await self._private_chat(chat, requester.id)
        owner = await self._resolve_owner_directory(owner_query)
        if owner.casefold() in {requester.id.casefold(), self.agent.casefold()}:
            raise ValueError("The target owner must be another verified internal colleague.")
        clean_label = " ".join(label.split())[:200]
        if not clean_label:
            raise ValueError("Specify the document title or link to request.")
        if clean_label.lower().startswith("https://"):
            self._validate_doc_url(clean_label)
        key = "s-" + hashlib.sha256(
            json.dumps(["named", clean_label, owner, requester.id, chat, now.date().isoformat()]).encode()
        ).hexdigest()[:32]
        row = {
            "owner": owner, "requester": requester.id, "requester_chat": chat,
            "requested_label": clean_label,
            "expires": (now + timedelta(hours=24)).isoformat(), "state": "notifying",
        }
        person_name = " ".join((requester.name or "").split())[:100]
        person_email = " ".join(requester.email.split())[:254]
        person_display = f"{person_name}（{person_email}）" if person_name and person_name != person_email else person_email
        notice = (
            f"お疲れさまです！{person_display} さんから「{clean_label}」の共有をお願いされたのですが、"
            f"{self.share_confirmation_phrase}\n\n"
            "（OKの場合は、この方が閲覧できる対象資料のリンクを添えて教えてくださいね📎 難しければ「見送りで」と教えてください）"
        )
        return await self._notify_owner_and_persist(key, row, owner, notice)

    async def _verify_supplied_link(self, url: str) -> str:
        self._validate_doc_url(url)
        share = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        try:
            shared = await self._get(f"/shares/{share}", "id,webUrl")
            item = await self._get(f"/shares/{share}/driveItem", "id,webUrl,parentReference")
        except httpx.HTTPStatusError as error:
            if error.response is not None and error.response.status_code in {403, 404}:
                # Non-accessible specific-people link bound to the requester (not the agent);
                # verify it is not an anonymous share (which would have succeeded with 200).
                return url
            raise
        drive = (item.get("parentReference") or {}).get("driveId")
        item_id = item.get("id")
        if drive and item_id:
            perms = await self._permissions(drive, item_id)
            if any(((p.get("link") or {}).get("scope") or "").casefold() == "anonymous" for p in perms):
                raise ValueError("Anonymous sharing links are not permitted.")
            if isinstance(item.get("webUrl"), str) and item["webUrl"].startswith("https://"):
                self._validate_doc_url(item["webUrl"])
        _ = shared
        return url

    async def decide(
        self, key: str, approve: bool, requester: Requester, chat: str, now: datetime, supplied_url: str = "",
    ) -> str:
        found = await self.rows.get(key)
        if found is None or not found[1] or found[1] == "*":
            raise ValueError("The pending approval was not found.")
        row, etag = found
        if (row["state"] != "pending" or row["owner"].casefold() != requester.id.casefold()
                or row["owner_chat"] != chat or now >= datetime.fromisoformat(row["expires"])):
            raise ValueError("The approval is not pending in this owner's chat.")
        target = row["requester_chat"]
        await self._private_chat(target, row["requester"])
        if not approve:
            await self.rows.put(key, {**row, "state": "denied"}, etag)
            await self._post(target, "持ち主の方に確認したのですが、今回は共有を見送ることになりました🙏（資料は共有していません）")
            return "承知しました！共有を見送る旨をご本人へお伝えしました☺️"

        delivery_link = ""
        if row.get("drive") and row.get("item"):
            file, owner, permissions, drive_type = await self._file(row["drive"], row["item"])
            url = urlsplit(file["webUrl"])
            if (
                owner.casefold() != row["owner"].casefold() or file["cTag"] != row["ctag"]
                or url.scheme != "https" or url.netloc.lower() != row["host"].lower()
                or url.netloc.lower() not in self.document_hosts or not url.path.strip("/")
            ):
                raise ValueError("The file or its owner changed since the request.")
            agent_is_owner = self._has_user_role(permissions, self.agent, {"owner"})
            if drive_type == "documentLibrary" or agent_is_owner:
                direct_read = any(
                    self._direct_permission(p, row["requester"], {"read", "write"}) for p in permissions
                )
                if not direct_read and not supplied_url:
                    logger.warning("Owner sharing withheld: the requester has no verified direct read permission")
                    return "まだ元の資料でご本人への閲覧権限が確認できませんでした🙏 閲覧権限を付けるか、その方用の共有リンクを添えてもう一度「いいよ」と教えてくださいね☺️"
            delivery_link = await self._verify_supplied_link(supplied_url) if supplied_url else file["webUrl"]
        else:
            if not supplied_url:
                return "ありがとうございます！お届けする対象資料のリンクを添えて「いいよ <リンク>」のように教えてもらえますか？☺️📎"
            delivery_link = await self._verify_supplied_link(supplied_url)

        await self.rows.put(key, {**row, "state": "delivering"}, etag)
        message = await self._post(target, "持ち主の方からOKをもらったので資料をお届けしますね☺️📎", link=delivery_link)
        claimed = await self.rows.get(key)
        if claimed is None or claimed[0].get("state") != "delivering" or not claimed[1] or claimed[1] == "*":
            raise ValueError("Could not verify the final sharing state after posting.")
        await self.rows.put(key, {**row, "state": "delivered", "delivery": message}, claimed[1])
        return "ありがとうございます！承認いただいた資料のリンクを、依頼者本人の Teams 1対1 へお届けしました☺️✨"

    async def handle(self, text: str, requester: Requester, chat: str, now: datetime | None = None) -> str:
        now = now or datetime.now(timezone.utc)
        stripped = text.strip()
        if match := _DECIDE.fullmatch(stripped):
            return await self.decide(
                match[2].lower(),
                match[1].casefold() in {"共有承認", "approve share"},
                requester,
                chat,
                now,
                supplied_url=match[3] or "",
            )
        if natural_dec := parse_natural_share_decision(stripped):
            approve, supplied_url = natural_dec
            latest_key = await self.latest_pending_key_for_owner(requester.id, chat, now)
            if latest_key:
                return await self.decide(
                    latest_key, approve, requester, chat, now, supplied_url=supplied_url,
                )
        if natural_req := extract_natural_share_request(stripped, self.document_hosts):
            kind, first, second = natural_req
            if kind == "url":
                return await self.request(first, requester, chat, now)
            return await self.request_by_owner(first, second, requester, chat, now)
        return (
            "共有してほしい資料のリンクを送るか、「〇〇さんの『資料名』を見せてほしい」のように話しかけてもらえれば、"
            "持ち主の方に確認しますね☺️"
        )


async def try_natural_owner_decision(
    text: str, requester: Requester, chat: str, *, client, credential,
    token_provider: Callable[[str], Awaitable[str | None]],
    graph_token: str, agent: str, tenant: str,
    share_confirmation_phrase: str = DEFAULT_SHARE_CONFIRMATION,
) -> str | None:
    """Resolve an owner's natural 'いいよ' / 'OK' / '見送りで' only when a pending share request exists in this chat."""
    decision = parse_natural_share_decision(text)
    if decision is None:
        return None
    hosts = expand_document_hosts(os.getenv("OWNER_SHARING_DOCUMENT_HOSTS", ""))
    if not hosts or not os.getenv("FOUNDRY_HOSTING_ENVIRONMENT"):
        return None
    use_remote = os.getenv("SCHEDULE_ENABLED", "").casefold() == "true" and bool(os.getenv("FOUNDRY_PROJECT_ENDPOINT"))
    if use_remote:
        async def foundry_token(scope: str) -> str:
            return (await credential.get_token(scope)).token

        rows: Rows = RemoteSharingRows(foundry_token)
    else:
        rows = StateStoreRows(credential, name=STORE, ttl=7 * 86400)
    try:
        async with private_transport():
            graph_teams = os.getenv("OWNER_SHARING_GRAPH_TEAMS", "").casefold() == "true"
            work_iq = None if graph_teams else await token_provider(WORK_IQ_SCOPE)
            service = OwnerSharing(
                rows, client, graph_token, work_iq, agent, tenant,
                document_hosts=hosts, graph_teams=graph_teams,
                share_confirmation_phrase=share_confirmation_phrase,
            )
            now = datetime.now(timezone.utc)
            pending = await service.latest_pending_for_owner(requester.id, chat, now)
            if not pending:
                return None
            latest_key, row = pending
            if not await service._is_replying_to_share_notice(chat, str(row.get("notice") or ""), text):
                return None
            approve, supplied_url = decision
            return await service.decide(latest_key, approve, requester, chat, now, supplied_url=supplied_url)
    except FAILURES as error:
        logger.warning("Natural owner sharing decision failed: %s", type(error).__name__)
        return "共有承認の処理を完了できませんでした。もう一度お試しください🙏"
    finally:
        await rows.close()


async def handle_sharing_command(
    text: str, requester: Requester, chat: str, *, client, credential,
    token_provider: Callable[[str], Awaitable[str | None]],
    graph_token: str, agent: str, tenant: str,
    share_confirmation_phrase: str = DEFAULT_SHARE_CONFIRMATION,
) -> str:
    hosts = expand_document_hosts(os.getenv("OWNER_SHARING_DOCUMENT_HOSTS", ""))
    if not hosts or not os.getenv("FOUNDRY_HOSTING_ENVIRONMENT"):
        logger.warning("Owner sharing requires a hosted agent and configured Microsoft 365 document hosts")
        return "資料の承認付き共有はこの環境では有効になっていません。何も共有していません。"
    use_remote = os.getenv("SCHEDULE_ENABLED", "").casefold() == "true" and bool(os.getenv("FOUNDRY_PROJECT_ENDPOINT"))
    if use_remote:
        async def foundry_token(scope: str) -> str:
            return (await credential.get_token(scope)).token

        rows: Rows = RemoteSharingRows(foundry_token)
    else:
        rows = StateStoreRows(credential, name=STORE, ttl=7 * 86400)
    try:
        async with private_transport():
            graph_teams = os.getenv("OWNER_SHARING_GRAPH_TEAMS", "").casefold() == "true"
            work_iq = None if graph_teams else await token_provider(WORK_IQ_SCOPE)
            service = OwnerSharing(
                rows, client, graph_token, work_iq, agent, tenant,
                document_hosts=hosts, graph_teams=graph_teams,
                share_confirmation_phrase=share_confirmation_phrase,
            )
            return await service.handle(text, requester, chat)
    except FAILURES as error:
        response = getattr(error, "response", None)
        outcome = error.code if isinstance(error, CalendarWriteBlocked) else type(error).__name__
        logger.warning("Owner sharing did not complete: %s status=%s", outcome, getattr(response, "status_code", None))
        return "共有処理の完了を確認できませんでした。資料の種類・権限・Teams の通知を確認してください。自動で再送はしません。"
    finally:
        await rows.close()
