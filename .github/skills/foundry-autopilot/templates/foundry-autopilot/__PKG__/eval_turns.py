"""Mirror each turn into the evaluation hub's ``<prefix>_evalturns`` table.

Same row shape as the self-hosted ``EvaluationDataverse.cs``, so the hub (AI チームメイト評価Hub)
shows Foundry-hosted teammates next to the others without a separate import. Scores stay empty:
the evaluator fills them in later against the same row name.

Written with the agent's own identity (``setup_agent_dataverse_user.py`` grants it the hub tables).
A dashboard row is never worth failing a turn over, so every error is logged and swallowed.
"""

from __future__ import annotations

import json
import logging
import os
import re
import hashlib
from uuid import uuid4
from datetime import datetime, timezone
from typing import Any, Sequence

from .dataverse import Dataverse, eval_agent_key

logger = logging.getLogger(__name__)

MAX_TEXT = 100_000


def enabled() -> bool:
    return (os.getenv("EVAL_SYNC_TO_DATAVERSE") or "true").strip().lower() != "false"


def acceptance_marker(message: str) -> str | None:
    matches = re.findall(
        r"\baccept-[0-9a-f]{32}-[a-z][a-z0-9-]{0,40}\b", message
    )
    return matches[-1] if matches else None


def source_of(activity: Any) -> str:
    """The hub's source labels: chat / mailbox / schedule."""
    if getattr(activity, "type", "") == "event":
        return "schedule"
    channel = str(getattr(activity, "channel_id", "") or "")
    return "mailbox" if channel.startswith(("email", "agents:email")) else "chat"


def tool_calls_json(names: Sequence[str], outcomes: Sequence[bool | None] = ()) -> str:
    if outcomes and len(outcomes) != len(names):
        raise ValueError("Tool results must match the recorded tool calls.")
    calls = []
    for index, name in enumerate(names):
        # MCP tools arrive as "<server>-<tool>"; the hub groups calls by server.
        server, _, tool = name.partition("-") if "-" in name else ("", "", name)
        call: dict[str, str | bool | None] = {"name": tool or name, "server": server} if server else {"name": name}
        if outcomes:
            call["success"] = outcomes[index]
        calls.append(call)
    return json.dumps(calls, ensure_ascii=False)


def conversation_key(conversation_id: str) -> str:
    if not conversation_id:
        return ""
    return hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()[:40]


class TurnMirror:
    def __init__(self, dataverse: Dataverse | None = None) -> None:
        self._dataverse = dataverse or Dataverse()
        self._prefix = (os.getenv("PUBLISHER_PREFIX") or "").strip()
        self._agent_key = eval_agent_key()

    @property
    def enabled(self) -> bool:
        return enabled() and bool(self._prefix and self._agent_key and self._dataverse.enabled)

    def row(self, *, query: str, response: str, tool_calls: Sequence[str], actor: str, source: str,
            tool_success: Sequence[bool | None] = (),
            occurred_on: datetime | None = None,
            started_on: datetime | None = None,
            completed_on: datetime | None = None,
            duration_ms: int = 0,
            conversation_id: str = "",
            session_id: str = "",
            operation_id: str = "",
            runtime_version: str = "",
            usage: dict[str, Any] | None = None,
            tool_events: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
        p = self._prefix
        when = (occurred_on or datetime.now(timezone.utc)).astimezone(timezone.utc)
        started = (started_on or when).astimezone(timezone.utc)
        completed = (completed_on or when).astimezone(timezone.utc)
        usage = usage or {}
        events = list(tool_events)
        failures = sum(event.get("success") is False for event in events)
        successes = sum(event.get("success") is True for event in events)
        retries = sum(int(event.get("attempt") or 1) > 1 for event in events)
        from .usage import cost_usd

        return {
            f"{p}_name": "turn-" + when.isoformat(),
            f"{p}_agentkey": self._agent_key,
            f"{p}_occurredon": when.isoformat(),
            f"{p}_actor": actor,
            f"{p}_source": source,
            f"{p}_query": query[:MAX_TEXT],
            f"{p}_response": response[:MAX_TEXT],
            f"{p}_toolcalls": tool_calls_json(tool_calls, tool_success),
            f"{p}_toolcount": len(tool_calls),
            f"{p}_conversationkey": conversation_key(conversation_id),
            f"{p}_conversationid": conversation_key(conversation_id),
            f"{p}_operationid": operation_id[:200],
            f"{p}_sessionid": session_id[:200],
            f"{p}_runtimeversion": runtime_version[:100],
            f"{p}_startedon": started.isoformat(),
            f"{p}_completedon": completed.isoformat(),
            f"{p}_durationms": max(int(duration_ms), 0),
            f"{p}_inputtokens": int(usage.get("input_tokens") or 0),
            f"{p}_outputtokens": int(usage.get("output_tokens") or 0),
            f"{p}_cachedtokens": int(usage.get("cache_read_tokens") or 0),
            f"{p}_costusd": cost_usd(usage) or 0,
            f"{p}_toolsuccesscount": successes,
            f"{p}_toolfailurecount": failures,
            f"{p}_toolretrycount": retries,
            f"{p}_analysisstatus": 1,
            f"{p}_analysisversion": "",
        }

    async def record(
        self, *,
        tool_events: Sequence[dict[str, Any]] = (),
        **kwargs: Any,
    ) -> None:
        if not self.enabled:
            return
        try:
            events = [dict(event) for event in tool_events]
            turn = self.row(tool_events=events, **kwargs)
            entity_set = f"{self._prefix}_evalturns"
            await self._dataverse.post(entity_set, turn)
            for ordinal, event in enumerate(events):
                await self._record_tool_event(turn[f"{self._prefix}_name"], ordinal, event)
        except Exception:  # noqa: BLE001
            logger.warning("Could not mirror the turn to the evaluation hub", exc_info=True)

    async def _record_tool_event(
        self, turn_name: str, ordinal: int, event: dict[str, Any]
    ) -> None:
        p = self._prefix
        success = event.get("success")
        error_class = str(event.get("error_class") or "")
        if success is True:
            status = 2
        elif success is False:
            status = (
                5
                if any(
                    marker in error_class.casefold()
                    for marker in ("deny", "blocked", "policy", "guard")
                )
                else 3
            )
        else:
            status = 1
        call_id = str(event.get("tool_call_id") or uuid4().hex)
        tool_name = str(event.get("name") or "unknown")
        server = str(event.get("server") or "")
        if not server and "-" in tool_name:
            server, _, tool_name = tool_name.partition("-")
        started = str(event.get("started_on") or datetime.now(timezone.utc).isoformat())
        record = {
            f"{p}_name": f"tool-{call_id}"[:200],
            f"{p}_agentkey": self._agent_key,
            f"{p}_turnname": turn_name[:200],
            f"{p}_toolcallid": call_id[:200],
            f"{p}_ordinal": ordinal,
            f"{p}_server": server[:200],
            f"{p}_toolname": tool_name[:200],
            f"{p}_startedon": started,
            f"{p}_completedon": str(event.get("completed_on") or started),
            f"{p}_durationms": max(int(event.get("duration_ms") or 0), 0),
            f"{p}_status": status,
            f"{p}_errorclass": error_class[:200],
            f"{p}_retryof": str(event.get("retry_of") or "")[:200],
            f"{p}_attempt": max(int(event.get("attempt") or 1), 1),
            f"{p}_argumenthash": str(event.get("argument_hash") or "")[:100],
            f"{p}_argumentpreview": str(event.get("argument_preview") or "")[:4000],
            f"{p}_resultsummary": str(event.get("result_summary") or "")[:4000],
            f"{p}_wasnecessary": 3,
            f"{p}_wastecategory": 1 if success is True and int(event.get("attempt") or 1) == 1 else 7,
        }
        await self._dataverse.post(f"{p}_evaltoolevents", record)

    async def close(self) -> None:
        await self._dataverse.close()
