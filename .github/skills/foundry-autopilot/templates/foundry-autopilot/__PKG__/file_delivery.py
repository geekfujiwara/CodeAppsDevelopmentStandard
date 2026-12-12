"""Hand a file the teammate produced to people, through its own OneDrive (feature block B14).

Files land under the agent's identity, so the normal auditing and retention rules apply and the
owner can revoke access. Interactive delivery uses a requester-specific link. Adding other
recipients is disabled until source-owner approval can be verified in code.
"""

from __future__ import annotations

import base64
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import quote

import httpx
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

TOOL_NAME = "deliver_file"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
FILES_READ_WRITE = "https://graph.microsoft.com/Files.ReadWrite"
UPLOAD_ROOT = "成果物"
# Graph's single-request upload stops at 250 MB; anything that large belongs elsewhere anyway.
MAX_BYTES = 100 * 1024 * 1024

TokenProvider = Callable[[str], Awaitable[Optional[str]]]


class DeliverFileParams(BaseModel):
    path: str = Field(description="Absolute path of the file you created in this session.")
    share_with: list[str] = Field(
        default_factory=list,
        description=(
            "Additional recipients are currently unsupported because their approval cannot be verified."
        ),
    )


def _allowed_roots() -> list[Path]:
    roots = [Path(os.path.expanduser("~")), Path("/tmp"), Path.cwd()]
    return [r.resolve() for r in roots if r.exists()]


def resolve_deliverable(path: str) -> Path | None:
    """Only files under the session's own work areas; never system files."""
    try:
        candidate = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    if not candidate.is_file():
        return None
    if not any(candidate == root or root in candidate.parents for root in _allowed_roots()):
        return None
    return candidate


async def save_file(client: httpx.AsyncClient, headers: dict[str, str], target: str,
                    data: bytes, *, conflict: str = "rename") -> dict:
    upload = await client.put(
        f"{GRAPH_BASE}/me/drive/root:/{target}:/content?@microsoft.graph.conflictBehavior={conflict}",
        headers=headers, content=data,
    )
    upload.raise_for_status()
    item = upload.json()
    if not isinstance(item, dict) or not item.get("id"):
        raise ValueError("OneDrive did not confirm the stored file.")
    return item


async def create_read_link(client, headers: dict[str, str], item_id: str, scope: str) -> str:
    link_response = await client.post(
        f"{GRAPH_BASE}/me/drive/items/{quote(item_id, safe='')}/createLink",
        headers=headers, json={"type": "view", "scope": scope},
    )
    link_response.raise_for_status()
    link = link_response.json().get("link") or {}
    if link.get("scope") != scope or not link.get("webUrl"):
        raise ValueError(f"OneDrive did not confirm the requested '{scope}' sharing scope.")
    return link["webUrl"]


async def save_and_link(client: httpx.AsyncClient, headers: dict[str, str], target: str,
                        data: bytes, *, requester: str = "") -> tuple[dict, str]:
    item = await save_file(client, headers, target, data)
    url = await create_read_link(client, headers, item["id"], "users" if requester else "organization")
    if requester:
        url = await grant_requester_read(client, headers, item["id"], url, requester)
    return item, url


async def grant_requester_read(client: httpx.AsyncClient, headers: dict[str, str], item_id: str, url: str,
                               requester: str) -> str:
    return await grant_users_read(client, headers, item_id, url, {requester})


async def grant_users_read(client: httpx.AsyncClient, headers: dict[str, str], item_id: str, url: str,
                           users: set[str], *, strict: bool = False) -> str:
    token = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    response = await client.post(
        f"{GRAPH_BASE}/shares/{token}/permission/grant",
        headers=headers, json={"recipients": [{"objectId": user} for user in sorted(users)], "roles": ["read"]},
    )
    if response.status_code != 200:
        raise ValueError(f"OneDrive did not bind the requester to the sharing link (HTTP {response.status_code}).")
    changed = [p for p in response.json().get("value", [])
               if (p.get("link") or {}).get("scope") == "users" and p.get("id")]
    if len(changed) != 1:
        raise ValueError("OneDrive did not return one updated specific-people link.")
    permission_id = quote(changed[0]["id"], safe="")
    original_item = quote(item_id, safe="")
    verification = await client.get(
        f"{GRAPH_BASE}/me/drive/items/{original_item}/permissions/{permission_id}", headers=headers,
    )
    verification.raise_for_status()
    permission = verification.json()
    link = permission.get("link") or {}
    def recipient_ids(value: Any) -> set[str]:
        identities = (
            value.get("grantedToIdentitiesV2")
            or value.get("grantedToIdentities")
            or value.get("grantedToV2")
            or value.get("grantedTo")
            or []
        )
        if isinstance(identities, dict):
            identities = [identities]
        result = {
            str(
                (entry.get("user") or entry.get("siteUser") or {}).get("id")
                or ""
            ).casefold()
            for entry in identities
            if isinstance(entry, dict)
            and (entry.get("user") or entry.get("siteUser"))
        }
        result.discard("")
        return result

    recipients = recipient_ids(permission)
    if not strict:
        recipients |= recipient_ids(changed[0])
    roles = {
        str(role).casefold() for role in (permission.get("roles") or [])
        if isinstance(role, str)
    }
    if (
        link.get("scope") != "users"
        or roles != {"read"}
        or recipients != {user.casefold() for user in users}
    ):
        logger.warning(
            "OneDrive permission read-back mismatch: scope=%s roles=%d "
            "recipientCount=%d recipientsMatched=%s",
            link.get("scope"),
            len(roles),
            len(recipients),
            recipients == {user.casefold() for user in users},
        )
        expected = "the intended recipients" if strict else "the authenticated requester"
        raise ValueError(f"OneDrive did not confirm a read-only link for exactly {expected}.")
    return str(link.get("webUrl") or url)


def build_delivery_tool(*, graph_token: TokenProvider, requester: str = "") -> Tool:
    async def handler(params: DeliverFileParams, _invocation: Any) -> str | ToolResult:
        if params.share_with:
            return ToolResult(
                text_result_for_llm="Additional recipients cannot be granted access until source-owner approval is verified. No file was uploaded or shared.",
                result_type="failure",
                error="recipient-approval-unavailable",
            )
        source = resolve_deliverable(params.path)
        if source is None:
            return "That path is not a file you created in this session. Save the file first, then call this tool with its path."
        data = source.read_bytes()
        if len(data) > MAX_BYTES:
            return f"{source.name} is {len(data):,} bytes, over the {MAX_BYTES:,}-byte limit. Tell the user it is too large to hand over this way."
        token = await graph_token(FILES_READ_WRITE)
        if not token:
            logger.warning("No Graph token for file delivery")
            return "The file could not be saved just now. Tell the user and offer to try again."
        headers = {"Authorization": f"Bearer {token}"}
        folder = f"{UPLOAD_ROOT}/{datetime.now():%Y-%m-%d}"
        target = quote(f"{folder}/{source.name}", safe="/")

        async with httpx.AsyncClient(timeout=180) as client:
            item, url = await save_and_link(
                client, headers, target, data, requester=requester
            )

        logger.info("Delivered %s (%d bytes)", item.get("name"), len(data))
        lines = [
            f"Saved as {item.get('name')} in the teammate's OneDrive ({folder}).",
            f"{'Requester-only' if requester else 'Organisation'} view link: {url}",
        ]
        lines.append("Give the user the link as a Markdown link with the file name. Do not show internal paths.")
        return "\n".join(lines)

    return define_tool(
        TOOL_NAME,
        description=(
            "Save a file you created (document, slide deck, spreadsheet, CSV, image) to your own "
            "OneDrive and get a view link for the requester or the organisation. "
            "Additional recipients cannot be granted access by this tool."
        ),
        handler=handler,
        params_type=DeliverFileParams,
        skip_permission=True,
    )
