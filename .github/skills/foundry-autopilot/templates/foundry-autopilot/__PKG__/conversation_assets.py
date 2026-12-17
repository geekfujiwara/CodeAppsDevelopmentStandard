"""Lazy, local handles for text, images, files and URLs from the same Teams conversation."""

from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx
from PIL import Image, ImageOps

from .incoming_files import sniff

logger = logging.getLogger(__name__)
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
FILES_READ_ALL = "https://graph.microsoft.com/Files.Read.All"
MAX_TEXT = 4_000
MAX_RECORDS = 40
MAX_RECALLED_ASSETS = 2
VISION_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_REFERENCE = re.compile(
    r"先ほど|さっき|前の|その画像|この画像|同じ画像|先ほどのファイル|前のファイル"
    r"|previous|earlier|that image|same image",
    re.IGNORECASE,
)
_URL = re.compile(r"https://[^\s<>\"')]+", re.IGNORECASE)

TokenProvider = Callable[[str], Awaitable[str | None]]


@dataclass(frozen=True)
class ConversationRecall:
    text: str
    attachments: list[dict[str, Any]]
    handles: list[str]


def plain(value: str) -> str:
    text = re.sub(r"<(?:br|p|div|li|ul|ol|table|tr|th|td)\b[^>]*>", " ", value, flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())


def asset_kind(content_type: str, name: str = "", url: str = "") -> str:
    if content_type in VISION_TYPES or Path(name).suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
        return "image"
    if url or name:
        return "file"
    return "text"


class ConversationAssets:
    """Store only handles and bounded text; raw image bytes never enter JSON history."""

    def __init__(self, chat_id: str, root: Path | None = None) -> None:
        if not chat_id:
            raise ValueError("Conversation asset storage needs the verified chat ID.")
        self.chat_id = chat_id
        key = hashlib.sha256(chat_id.encode()).hexdigest()[:24]
        self.root = (root or Path.home() / "conversation-assets") / key
        self.path = self.root / "index.json"
        self.records = self._load()

    def _load(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Conversation asset index could not be read; starting with an empty index.")
            return []
        records = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            return []
        return [record for record in records if isinstance(record, dict)][-MAX_RECORDS:]

    def _save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"version": 1, "records": self.records[-MAX_RECORDS:]},
                       ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @staticmethod
    def _safe_name(name: str) -> str:
        value = re.sub(r"[^\w.\-() ]+", "_", Path(name or "").name).strip(" .")
        return value[:120] or "asset.bin"

    def remember_text(self, text: str, *, actor: str, message_id: str = "") -> None:
        value = plain(text)[:MAX_TEXT]
        if not value:
            return
        self.records.append({
            "id": "text-" + hashlib.sha256((message_id + value).encode()).hexdigest()[:16],
            "kind": "text", "actor": actor, "messageId": message_id, "text": value,
        })
        self._save()

    def remember_file(self, path: Path, *, actor: str, name: str = "", content_type: str = "",
                      message_id: str = "") -> str:
        data = path.read_bytes()
        identifier = "file-" + hashlib.sha256(data).hexdigest()[:20]
        self.records.append({
            "id": identifier, "kind": asset_kind(content_type, name), "actor": actor,
            "messageId": message_id, "name": self._safe_name(name or path.name),
            "contentType": content_type, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "path": str(path.resolve()),
        })
        self._save()
        return identifier

    def remember_output_image(self, data: bytes, content_type: str, name: str) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        mime, final_name = sniff(data, content_type, self._safe_name(name))
        target = self.root / final_name
        if target.exists():
            target = self.root / (target.stem + "-" + hashlib.sha256(data).hexdigest()[:8] + target.suffix)
        target.write_bytes(data)
        return self.remember_file(target, actor="agent", name=target.name, content_type=mime)

    def remember_private_draft(self, filename: str, data: bytes, content_type: str) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        name = Path(self._safe_name(filename))
        digest = hashlib.sha256(data).hexdigest()
        target = self.root / f"{name.stem}-{digest[:12]}{name.suffix}"
        try:
            with target.open("xb") as file:
                file.write(data)
        except FileExistsError:
            if target.is_symlink() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError("The private draft could not be verified in the original conversation.")
        if not any(row.get("path") == str(target.resolve()) for row in self.records):
            self.remember_file(target, actor="agent", name=target.name, content_type=content_type)
        return f"Validated private draft saved in the original conversation's workspace: {target.name}. Not shared or delivered."

    def remember_url(self, url: str, *, actor: str, name: str = "", message_id: str = "") -> None:
        if not (url.startswith("https://") and (
            "sharepoint.com" in url.lower() or "1drv.ms" in url.lower() or "onedrive" in url.lower()
        )):
            return
        identifier = "url-" + hashlib.sha256(url.encode()).hexdigest()[:20]
        self.records.append({
            "id": identifier, "kind": asset_kind("", name or url, url),
            "actor": actor, "messageId": message_id,
            "name": self._safe_name(name or url.rpartition("/")[2]), "contentType": "",
            "url": url,
        })
        self._save()

    def remember_output_urls(self, text: str, *, actor: str = "agent") -> None:
        for url in _URL.findall(text):
            self.remember_url(html.unescape(url), actor=actor)

    def latest_path(self, kind: str) -> Path | None:
        for record in reversed(self.records):
            if record.get("kind") != kind:
                continue
            path = record.get("path")
            if isinstance(path, str) and Path(path).is_file():
                return Path(path)
        return None

    @staticmethod
    def preview(path: Path) -> tuple[bytes, str]:
        data = path.read_bytes()
        try:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                if image.mode not in {"RGB", "L"}:
                    image = image.convert("RGB")
                elif image.mode == "L":
                    image = image.convert("RGB")
                image.thumbnail((768, 768), Image.Resampling.LANCZOS)
                output = io.BytesIO()
                image.save(output, format="JPEG", quality=76, optimize=True)
                return output.getvalue(), "image/jpeg"
        except (OSError, ValueError):
            return data, "image/png"

    def attachments(self, record: dict) -> list[dict[str, Any]]:
        path_value = record.get("path")
        if not isinstance(path_value, str):
            return []
        path = Path(path_value)
        if not path.is_file():
            return []
        items: list[dict[str, Any]] = [{
            "type": "file", "path": str(path), "displayName": record.get("name") or path.name,
        }]
        if record.get("kind") == "image":
            data, mime = self.preview(path)
            items.append({
                "type": "blob", "data": base64.b64encode(data).decode("ascii"),
                "mimeType": mime, "displayName": record.get("name") or path.name,
            })
        return items

    async def hydrate_url(self, record: dict, graph_token: TokenProvider) -> dict | None:
        url = record.get("url")
        if not isinstance(url, str) or record.get("path"):
            return record
        token = await graph_token(FILES_READ_ALL)
        if not token:
            return None
        share = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            response = await client.get(
                f"{GRAPH_BASE}/shares/{quote(share, safe='')}/driveItem/content",
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code != 200:
            logger.warning("Conversation OneDrive hydration returned %s", response.status_code)
            return None
        content_type = response.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0]
        filename = response.headers.get("Content-Disposition", "").partition("filename=")[2].strip('"')
        mime, final_name = sniff(response.content, content_type, filename or record.get("name") or "shared-file")
        target = self.root / self._safe_name(final_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(response.content)
        updated = {**record, "path": str(target.resolve()), "contentType": mime,
                   "name": final_name, "size": len(response.content)}
        self.records = [updated if item.get("id") == record.get("id") else item for item in self.records]
        self._save()
        return updated

    async def recall(self, message: str, graph_token: TokenProvider) -> ConversationRecall | None:
        from .semantic_intent import current_intent
        intent = current_intent()
        if intent is None or intent.reference == "none":
            return None
        assets = [record for record in reversed(self.records) if record.get("kind") in {"image", "file"}]
        if intent.reference == "image":
            assets = [record for record in assets if record.get("kind") == "image"]
        selected: list[dict] = []
        for record in assets:
            hydrated = await self.hydrate_url(record, graph_token)
            if hydrated and hydrated.get("path"):
                selected.append(hydrated)
            if len(selected) >= MAX_RECALLED_ASSETS:
                break
        texts = [
            str(record.get("text") or "")
            for record in list(reversed(self.records)) if record.get("kind") == "text"
        ][:3]
        items = [item for record in selected for item in self.attachments(record)]
        if not texts and not items:
            return None
        handles = [str(record["id"]) for record in selected]
        description = "\n".join(
            [
                "同じ会話の履歴から、依頼に直接関係する参照だけを取り出しました。",
                "画像のbase64は履歴へ保存せず、このターンだけ縮小プレビューを添付しています。",
                *[f"- 資産 {record['id']}: {record.get('name')} / 作業パス {record.get('path')}" for record in selected],
                *[f"- 直前の会話: {text}" for text in reversed(texts)],
            ]
        )
        return ConversationRecall(text=description, attachments=items, handles=handles)

