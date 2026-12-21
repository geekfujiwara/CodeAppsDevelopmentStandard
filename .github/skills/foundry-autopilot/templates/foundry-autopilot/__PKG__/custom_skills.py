"""Create and activate owner-approved custom Agent Skills in the evaluation hub."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any

from copilot import Tool, define_tool
from copilot.tools import ToolResult
from azure.core.exceptions import AzureError
import httpx
from pydantic import BaseModel, Field

from .dataverse import Dataverse, eval_agent_key, odata_literal

logger = logging.getLogger(__name__)
CREATE_TOOL = "create_custom_skill"
UPDATE_TOOL = "update_custom_skill"
TRIGGER_PREFIX = "CUSTOM_SKILL_TRIGGERS="
BODY_MAX = 8_000
SKILL_MAX = 50
INDEX_TTL_SECONDS = 30
class CustomSkillParams(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,60}$")
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=500)
    triggers: list[str] = Field(min_length=1, max_length=8)
    instructions: str = Field(min_length=20, max_length=BODY_MAX)


class UpdateCustomSkillParams(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,60}$")
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    old_text: str = Field(min_length=1, max_length=BODY_MAX)
    new_text: str = Field(max_length=BODY_MAX)


class SkillName(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,60}$")


def skill_body(params: CustomSkillParams) -> str:
    triggers = [value.strip() for value in params.triggers if value.strip()]
    if "\n" in params.title or "\r" in params.title:
        raise ValueError("Custom Skill titles must stay on one line.")
    if len(triggers) != len(params.triggers) or any(
        len(value) < 2
        or len(value) > 80
        or "\n" in value
        or "\r" in value
        for value in triggers
    ):
        raise ValueError("Custom Skill triggers must be distinct short phrases.")
    if len(set(value.casefold() for value in triggers)) != len(triggers):
        raise ValueError("Custom Skill triggers must be unique.")
    quoted = "\n".join(
        f"  - {json.dumps(value, ensure_ascii=False)}" for value in triggers
    )
    body = (
        "---\n"
        f"name: {json.dumps(params.name)}\n"
        f"description: {json.dumps(params.summary, ensure_ascii=False)}\n"
        "category: custom\n"
        f"triggers:\n{quoted}\n"
        "---\n\n"
        f"# {params.title}\n\n"
        f"{params.instructions.strip()}\n"
    )
    if len(body.encode("utf-8")) > BODY_MAX + 2_000:
        raise ValueError("The generated Custom Skill is too large.")
    return body


def summary_index(summary: str, triggers: list[str]) -> str:
    return (
        summary.strip()
        + "\n"
        + TRIGGER_PREFIX
        + json.dumps(triggers, ensure_ascii=False, separators=(",", ":"))
    )


def indexed_triggers(summary: str) -> list[str]:
    if TRIGGER_PREFIX not in summary:
        return []
    try:
        value = json.loads(summary.split(TRIGGER_PREFIX, 1)[1].strip())
    except (json.JSONDecodeError, TypeError):
        return []
    return [
        str(item)
        for item in value
        if isinstance(item, str)
    ] if isinstance(value, list) else []


class CustomSkillStore:
    def __init__(
        self,
        *,
        prefix: str | None = None,
        agent_key: str | None = None,
    ) -> None:
        self.prefix = (prefix or os.getenv("PUBLISHER_PREFIX", "")).strip()
        self.agent_key = (agent_key or eval_agent_key()).strip()
        self._dataverse = Dataverse()
        self._index_cache: tuple[float, list[dict[str, Any]]] | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.prefix and self.agent_key and self._dataverse.enabled)

    async def close(self) -> None:
        await self._dataverse.close()

    async def _catalog_rows(self) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        entity_set = f"{self.prefix}_skills"
        key = f"{self.prefix}_"
        query = (
            f"{entity_set}?$select={key}skillid,{key}skillkey,"
            f"{key}name,{key}summary"
            f"&$filter={key}agentkey eq '{odata_literal(self.agent_key)}'"
            f" and {key}builtin eq false&$top={SKILL_MAX}"
        )
        now = time.monotonic()
        if self._index_cache and now - self._index_cache[0] < INDEX_TTL_SECONDS:
            rows = self._index_cache[1]
        else:
            rows = (await self._dataverse.get(query)).get("value") or []
            self._index_cache = (now, rows)
        return rows

    async def catalog(self) -> dict[str, str]:
        key = f"{self.prefix}_"
        return {str(row[f"{key}name"]): str(row.get(f"{key}summary") or "")
                for row in await self._catalog_rows() if row.get(f"{key}name")}

    async def activate_requested(self, message: str) -> tuple[str, list[str]]:
        from .semantic_intent import current_intent
        intent = current_intent()
        if intent is not None and not intent.custom_skills:
            return "", []
        rows = await self._catalog_rows()
        key, entity_set = f"{self.prefix}_", f"{self.prefix}_skills"
        folded = message.casefold()
        matches = []
        for row in rows:
            triggers = indexed_triggers(
                str(row.get(f"{key}summary") or "")
            )
            if (str(row.get(f"{key}name") or "") in intent.custom_skills if intent is not None
                    else any(trigger.casefold() in folded for trigger in triggers)):
                matches.append(row)
        if not matches:
            return "", []
        if len(matches) > 1:
            logger.warning(
                "Custom Skill activation is ambiguous: %d rows for agent %s",
                len(matches),
                self.agent_key,
            )
            return "", []
        row = matches[0]
        skill_id = str(row.get(f"{key}skillid") or "")
        if not skill_id:
            raise ValueError("The matched Custom Skill has no row identifier.")
        body = await self._dataverse.get(
            f"{entity_set}({skill_id})?$select={key}body,{key}name"
        )
        content = str(body.get(f"{key}body") or "")
        name = str(body.get(f"{key}name") or row.get(f"{key}name") or "")
        if not content or not re.fullmatch(
            r"[a-z][a-z0-9-]{0,60}", name
        ):
            raise ValueError("The matched Custom Skill is incomplete.")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
        return (
            f'<AGENT_SKILL name="{name}" hash="{digest}">\n{content}\n</AGENT_SKILL>',
            [name],
        )

    async def get_named_body(self, name: str) -> str:
        if not self.enabled:
            return ""
        entity_set = f"{self.prefix}_skills"
        key = f"{self.prefix}_"
        skill_key = f"{self.agent_key}:{name}"
        query = (
            f"{entity_set}?$select={key}skillid,{key}body,{key}name"
            f"&$filter={key}skillkey eq '{odata_literal(skill_key)}'"
            f" and {key}builtin eq false&$top=1"
        )
        rows = (await self._dataverse.get(query)).get("value") or []
        if not rows:
            return ""
        return str(rows[0].get(f"{key}body") or "")

    async def delete_named(self, name: str) -> bool:
        if not self.enabled:
            return False
        entity_set = f"{self.prefix}_skills"
        key = f"{self.prefix}_"
        skill_key = f"{self.agent_key}:{name}"
        query = (
            f"{entity_set}?$select={key}skillid"
            f"&$filter={key}skillkey eq '{odata_literal(skill_key)}'"
            f" and {key}builtin eq false&$top=2"
        )
        rows = (await self._dataverse.get(query)).get("value") or []
        deleted = False
        for row in rows:
            row_id = str(row.get(f"{key}skillid") or "")
            if row_id:
                await self._dataverse.delete(entity_set, row_id, ignore_missing=True)
                deleted = True
        self._index_cache = None
        return deleted

    async def update(self, params: UpdateCustomSkillParams) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("Custom Skill storage is not configured.")
        entity_set, key = f"{self.prefix}_skills", f"{self.prefix}_"
        skill_key = f"{self.agent_key}:{params.name}"
        query = (
            f"{entity_set}?$select={key}skillid,{key}skillkey,{key}name,"
            f"{key}body,{key}builtin"
            f"&$filter={key}skillkey eq '{odata_literal(skill_key)}'"
            f" and {key}builtin eq false&$top=2"
        )
        rows = (await self._dataverse.get(query)).get("value") or []
        if len(rows) != 1:
            raise ValueError("The Custom Skill is missing or ambiguous.")
        row = rows[0]
        body = row.get(f"{key}body")
        etag = row.get("@odata.etag")
        row_id = row.get(f"{key}skillid")
        if (row.get(f"{key}skillkey") != skill_key
                or row.get(f"{key}name") != params.name
                or row.get(f"{key}builtin") is not False
                or not isinstance(body, str) or not etag or not row_id):
            raise ValueError("The Custom Skill identity or version could not be verified.")
        if hashlib.sha256(body.encode("utf-8")).hexdigest() != params.expected_sha256:
            raise ValueError("The Custom Skill changed since it was read.")
        match = re.match(r"\A---\r?\n.*?\r?\n---\r?\n", body, re.DOTALL)
        if match is None:
            raise ValueError("The Custom Skill front matter is invalid.")
        instructions = body[match.end():]
        if instructions.count(params.old_text) != 1:
            raise ValueError("The requested text must occur exactly once in the instructions.")
        updated_body = body[:match.end()] + instructions.replace(params.old_text, params.new_text, 1)
        if updated_body == body or len(updated_body.encode("utf-8")) > BODY_MAX + 2_000:
            raise ValueError("The Custom Skill change is empty or too large.")
        updated = await self._dataverse.try_patch(
            entity_set, str(row_id), {f"{key}body": updated_body}, etag=etag
        )
        if not updated:
            raise ValueError("The Custom Skill changed concurrently; read it again.")
        self._index_cache = None
        read_back = await self._dataverse.get(
            f"{entity_set}({row_id})?$select={key}skillid,{key}skillkey,{key}name,{key}body,{key}builtin"
        )
        if (read_back.get(f"{key}skillid") != row_id
                or read_back.get(f"{key}skillkey") != skill_key
                or read_back.get(f"{key}name") != params.name
                or read_back.get(f"{key}builtin") is not False
                or read_back.get(f"{key}body") != updated_body):
            raise ValueError("The update could not be verified; inspect the current skill before retrying.")
        return {"id": row_id, "name": params.name, "sha256": hashlib.sha256(updated_body.encode("utf-8")).hexdigest()}

    async def upsert_raw_skill(
        self,
        *,
        name: str,
        title: str,
        summary: str,
        triggers: list[str],
        raw_body: str,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("Custom Skill storage is not configured.")
        if not re.fullmatch(r"^[a-z][a-z0-9-]{0,60}$", name):
            raise ValueError("Skill name must be kebab-case.")
        if len(raw_body.encode("utf-8")) > BODY_MAX + 2_000:
            raise ValueError("The Custom Skill body is too large.")
        entity_set = f"{self.prefix}_skills"
        key = f"{self.prefix}_"
        skill_key = f"{self.agent_key}:{name}"
        query = (
            f"{entity_set}?$select={key}skillid"
            f"&$filter={key}skillkey eq '{odata_literal(skill_key)}'"
            f" and {key}builtin eq false&$top=2"
        )
        rows = (await self._dataverse.get(query)).get("value") or []
        record = {
            f"{key}name": name,
            f"{key}skillkey": skill_key,
            f"{key}agentkey": self.agent_key,
            f"{key}title": title.strip()[:120],
            f"{key}summary": summary_index(summary, list(triggers)),
            f"{key}body": raw_body,
            f"{key}builtin": False,
            f"{key}syncedon": datetime.now(timezone.utc).isoformat(),
        }
        if rows:
            row_id = str(rows[0][f"{key}skillid"])
            await self._dataverse.patch(entity_set, row_id, record)
            updated = True
        else:
            row_id = await self._dataverse.post_created(entity_set, record)
            updated = False
        self._index_cache = None
        read_back = await self._dataverse.get(
            f"{entity_set}({row_id})?$select={key}skillid,{key}skillkey,{key}name,{key}body,{key}builtin"
        )
        if (
            read_back.get(f"{key}skillid") != row_id
            or read_back.get(f"{key}skillkey") != skill_key
            or read_back.get(f"{key}body") != raw_body
            or read_back.get(f"{key}builtin") is not False
        ):
            raise ValueError("The Custom Skill did not read back exactly after upsert.")
        return {"id": row_id, "name": name, "updated": updated}

    async def create(self, params: CustomSkillParams) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("Custom Skill storage is not configured.")
        body = skill_body(params)
        entity_set = f"{self.prefix}_skills"
        key = f"{self.prefix}_"
        skill_key = f"{self.agent_key}:{params.name}"
        query = (
            f"{entity_set}?$select={key}skillid,{key}body,{key}name,"
            f"{key}skillkey"
            f"&$filter={key}skillkey eq '{odata_literal(skill_key)}'&$top=2"
        )
        rows = (await self._dataverse.get(query)).get("value") or []
        if rows:
            if (
                len(rows) == 1
                and rows[0].get(f"{key}name") == params.name
                and rows[0].get(f"{key}body") == body
            ):
                self._index_cache = None
                return {
                    "id": rows[0][f"{key}skillid"],
                    "name": params.name,
                    "reused": True,
                }
            raise ValueError(
                "A different Custom Skill already uses this name."
            )
        count = (
            await self._dataverse.get(
                f"{entity_set}?$select={key}skillid"
                f"&$filter={key}agentkey eq '{odata_literal(self.agent_key)}'"
                f" and {key}builtin eq false&$top={SKILL_MAX + 1}"
            )
        ).get("value") or []
        if len(count) >= SKILL_MAX:
            raise ValueError("The teammate already has 50 Custom Skills.")
        record = {
            f"{key}name": params.name,
            f"{key}skillkey": skill_key,
            f"{key}agentkey": self.agent_key,
            f"{key}title": params.title,
            f"{key}summary": summary_index(
                params.summary, list(params.triggers)
            ),
            f"{key}body": body,
            f"{key}builtin": False,
            f"{key}syncedon": datetime.now(timezone.utc).isoformat(),
        }
        row_id = await self._dataverse.post_created(entity_set, record)
        self._index_cache = None
        read_back = await self._dataverse.get(
            f"{entity_set}({row_id})?$select={key}skillid,{key}skillkey,"
            f"{key}name,{key}body,{key}builtin"
        )
        if (
            read_back.get(f"{key}skillid") != row_id
            or read_back.get(f"{key}skillkey") != skill_key
            or read_back.get(f"{key}name") != params.name
            or read_back.get(f"{key}body") != body
            or read_back.get(f"{key}builtin") is not False
        ):
            await self._dataverse.delete(
                entity_set, row_id, ignore_missing=True
            )
            raise ValueError(
                "The Custom Skill did not read back exactly after creation."
            )
        return {"id": row_id, "name": params.name, "reused": False}


def build_custom_skill_tool(*, store: CustomSkillStore) -> Tool | None:
    if not store.enabled:
        return None

    async def create(
        params: CustomSkillParams, _invocation
    ) -> str | ToolResult:
        try:
            result = await store.create(params)
        except (AzureError, httpx.HTTPError, OSError, ValueError) as error:
            logger.warning("Custom Skill creation failed: %s", error)
            return ToolResult(
                text_result_for_llm=(
                    "The Custom Skill was not created and read back."
                ),
                result_type="failure",
                error="custom-skill-create-failed",
            )
        return json.dumps(result, ensure_ascii=False)

    return define_tool(
        CREATE_TOOL,
        description=(
            "Create one owner-approved reusable Agent Skill in the shared "
            "evaluation hub. Use a kebab-case name, natural trigger phrases, "
            "and concrete instructions. The skill becomes available on the "
            "next turn without adding it to the container."
        ),
        handler=create,
        params_type=CustomSkillParams,
    )


def build_custom_skill_read_tool(
    *, store: CustomSkillStore, skill_urls: set[str] | None = None,
) -> Tool | None:
    if not store.enabled:
        return None

    async def read(params: SkillName, _invocation) -> str:
        if params.name not in await store.catalog():
            raise ValueError("The requested skill is not in this owner's verified catalog.")
        body = await store.get_named_body(params.name)
        if not body:
            raise ValueError("The requested custom skill body is unavailable.")
        if skill_urls is not None:
            from .public_url import requested_urls

            skill_urls.update(requested_urls(body))
        return json.dumps({
            "name": params.name, "body": body,
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        }, ensure_ascii=False)

    return define_tool(
        "read_custom_skill",
        description="Read a custom skill and its SHA-256 before using or updating it.",
        handler=read,
        params_type=SkillName,
    )


def build_custom_skill_update_tool(*, store: CustomSkillStore) -> Tool | None:
    if not store.enabled:
        return None

    async def update(params: UpdateCustomSkillParams, _invocation) -> str | ToolResult:
        try:
            result = await store.update(params)
        except (AzureError, httpx.HTTPError, OSError, ValueError) as error:
            logger.warning("Custom Skill update failed: %s", error)
            return ToolResult(
                text_result_for_llm="The update was not verified. Read the current skill before any retry.",
                result_type="failure",
                error="custom-skill-update-unverified",
            )
        return json.dumps(result, ensure_ascii=False)

    return define_tool(
        UPDATE_TOOL,
        description=(
            "Update exactly one owner-approved custom skill after read_custom_skill. "
            "Supply the returned SHA-256 and one exact unique old_text from the instructions "
            "with its requested replacement. Front matter and triggers cannot be edited. "
            "Only make the changes authorized by the owner; read back and report failures."
        ),
        handler=update,
        params_type=UpdateCustomSkillParams,
    )
