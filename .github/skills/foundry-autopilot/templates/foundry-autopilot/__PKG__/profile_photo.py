"""Read the hired teammate's own profile photo and post it to the conversation."""

from __future__ import annotations

import io
import logging
from typing import Any, Awaitable, Callable

import httpx
from copilot import Tool, define_tool
from copilot.tools import ToolResult
from PIL import Image
from pydantic import BaseModel

logger = logging.getLogger(__name__)

TOOL_NAME = "show_own_profile_photo"
GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
MAX_BYTES = 5_000_000


class ProfilePhotoParams(BaseModel):
    pass


GraphToken = Callable[[str], Awaitable[str | None]]
PhotoSink = Callable[[bytes, str, str], Awaitable[None]]


def _verified_image(data: bytes, content_type: str) -> None:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("The profile photo is empty or too large for Teams.")
    if not content_type.casefold().startswith("image/"):
        raise ValueError("Graph did not return an image profile photo.")
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > 12_000_000:
            raise ValueError("The profile photo exceeds the supported pixel count.")
        image.load()


async def fetch_agent_profile_photo(
    client: httpx.AsyncClient, token: str, agent_id: str
) -> tuple[bytes, str]:
    headers = {"Authorization": f"Bearer {token}"}
    identity = await client.get(
        "/me", params={"$select": "id"}, headers=headers
    )
    identity.raise_for_status()
    if str((identity.json() or {}).get("id") or "").casefold() != agent_id.casefold():
        raise ValueError("The Graph /me identity is not this hired agent.")
    return await read_profile_photo(client, headers, "/me/photo/$value")


async def read_profile_photo(
    client: httpx.AsyncClient, headers: dict[str, str], path: str,
) -> tuple[bytes, str]:
    async with client.stream("GET", path, headers=headers) as response:
        if response.status_code == 404:
            raise FileNotFoundError("Graph has no profile photo for the verified user.")
        response.raise_for_status()
        content_type = str(response.headers.get("Content-Type") or "image/jpeg").partition(";")[0].strip()
        buffer = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=65536):
            if len(buffer) + len(chunk) > MAX_BYTES:
                raise ValueError("The profile photo is too large for Teams.")
            buffer.extend(chunk)
        data = bytes(buffer)
    try:
        _verified_image(data, content_type)
    except Image.DecompressionBombError as error:
        raise ValueError("The profile photo exceeds the supported pixel count.") from error
    return data, content_type


def build_profile_photo_tool(
    *,
    graph_token: GraphToken,
    agent_id: str,
    display_name: str,
    on_photo: PhotoSink,
) -> Tool | None:
    if not agent_id:
        return None

    async def show(
        _params: ProfilePhotoParams, _invocation: Any
    ) -> str | ToolResult:
        token = await graph_token(GRAPH_SCOPE)
        if not token:
            return ToolResult(
                text_result_for_llm=(
                    "The hired agent's delegated Graph token is unavailable. "
                    "Do not claim that its photo is missing."
                ),
                result_type="failure",
                error="agent-photo-token-unavailable",
            )
        try:
            async with httpx.AsyncClient(
                base_url=GRAPH, timeout=30, follow_redirects=False
            ) as client:
                try:
                    data, content_type = await fetch_agent_profile_photo(
                        client, token, agent_id
                    )
                except FileNotFoundError:
                    return ToolResult(
                        text_result_for_llm=(
                            "The hired agent user has no profile photo in Microsoft Graph."
                        ),
                        result_type="failure",
                        error="agent-photo-not-set",
                    )
                await on_photo(
                    data,
                    content_type,
                    f"{display_name or 'AI teammate'} profile photo",
                )
        except (OSError, ValueError, httpx.HTTPError) as error:
            logger.warning("Agent profile-photo retrieval failed: %s", error)
            return ToolResult(
                text_result_for_llm=(
                    "The Graph profile photo could not be retrieved and verified. "
                    "Do not use Work IQ as a substitute."
                ),
                result_type="failure",
                error="agent-photo-retrieval-failed",
            )
        return (
            f"Done: {display_name or 'the teammate'}'s profile photo was retrieved "
            "from Microsoft Graph and posted as an image in this conversation."
        )

    return define_tool(
        TOOL_NAME,
        description=(
            "Show this hired AI teammate's own profile photo in Teams. Use whenever "
            "the user asks for the teammate's face, avatar, profile picture, or photo. "
            "This reads the agent user's Graph /me photo and never uses Work IQ."
        ),
        handler=show,
        params_type=ProfilePhotoParams,
        skip_permission=True,
    )
