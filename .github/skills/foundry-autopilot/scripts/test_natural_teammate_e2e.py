#!/usr/bin/env python3
"""Verify natural colleague conversations, plan-once entrusted tasks, live Skill tuning, and natural owner sharing.

Unlike synthetic marker tests, every message sent by this runner is an ordinary human conversation
without test IDs, tool names, or internal jargon. Correlation with Evaluation Hub and Teams replies
uses message timestamps and the natural prompt text itself.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
FORBIDDEN_ARTIFICIAL_TERMS = (
    "識別子:",
    "テスト識別子",
    "検証テスト",
    "合成テスト",
    "Work IQ",
    "directReports",
    "accept_entrusted_task",
    "update_confirmation_skill",
    "共有依頼 ",
    "共有承認 ",
)


def assert_natural_prompt(prompt: str) -> None:
    for term in FORBIDDEN_ARTIFICIAL_TERMS:
        if term.casefold() in prompt.casefold():
            raise ValueError(f"Prompt contains artificial test/tool hint {term!r}: {prompt}")


def assert_plan_once(reply: str, tools: list[str]) -> None:
    if "accept_entrusted_task" in tools:
        raise ValueError("Plan-once mode registered the task before the user agreed.")
    if re.search(r"承認します.{0,24}明示|明示.{0,24}承認します|識別子|承認コマンド", reply):
        raise ValueError("The plan required an acknowledgement in a fixed format.")
    if not re.search(r"(?:こんな流れ|この流れ|この進め方|この段取り|こんな感じ).{0,24}(?:[？?]|どうでしょう)", reply):
        raise ValueError("Plan-once mode did not ask for an informal agreement to the proposed flow.")


def plain_text(raw: str) -> str:
    blocks = r"</?(?:br|p|div|li|ul|ol|h[1-6])\b[^>]*>"
    stripped = html.unescape(re.sub(r"<[^>]+>", "", re.sub(blocks, "\n", raw or "", flags=re.I)))
    return re.sub(r"\n{3,}", "\n\n", stripped).strip()


def load_env_dict(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, _, v = stripped.partition("=")
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def ensure_one_on_one_chat(token: str, me_id: str, agent_id: str) -> str:
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = requests.get(
        f"{GRAPH}/me/chats",
        headers=headers,
        params={"$filter": "chatType eq 'oneOnOne'", "$expand": "members", "$top": 50},
        timeout=30,
    )
    if resp.status_code == 200:
        wanted = {me_id.casefold(), agent_id.casefold()}
        for ch in resp.json().get("value") or []:
            m_ids = {str(m.get("userId") or "").casefold() for m in (ch.get("members") or [])}
            if m_ids == wanted and ch.get("id"):
                return str(ch["id"])
    created = requests.post(
        f"{GRAPH}/chats",
        headers=headers,
        json={
            "chatType": "oneOnOne",
            "members": [
                {
                    "@odata.type": "#microsoft.graph.aadUserConversationMember",
                    "roles": ["owner"],
                    "user@odata.bind": f"{GRAPH}/users('{uid}')",
                }
                for uid in (me_id, agent_id)
            ],
        },
        timeout=30,
    )
    created.raise_for_status()
    return str(created.json()["id"])


def send_teams_message(token: str, chat_id: str, text: str) -> dict[str, Any]:
    assert_natural_prompt(text)
    resp = requests.post(
        f"{GRAPH}/chats/{chat_id}/messages",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"body": {"contentType": "text", "content": text}},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def wait_agent_reply(
    token: str,
    chat_id: str,
    agent_id: str,
    sent_iso: str,
    *,
    timeout_sec: int = 180,
    settle_sec: float = 4.0,
) -> list[dict[str, Any]]:
    """Wait until the hired agent posts its substantive reply after *sent_iso*."""
    deadline = time.monotonic() + timeout_sec
    sent_dt = datetime.fromisoformat(sent_iso.replace("Z", "+00:00"))
    seen_ids: set[str] = set()
    last_new_at: float | None = None
    collected: list[dict[str, Any]] = []
    read_failures = 0

    while time.monotonic() < deadline:
        try:
            resp = requests.get(
                f"{GRAPH}/chats/{chat_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                params={"$top": 12},
                timeout=30,
            )
        except (requests.ConnectionError, requests.Timeout) as error:
            read_failures += 1
            if read_failures >= 3:
                raise
            print(f"Teams reply read interrupted ({type(error).__name__}); retrying read only.", file=sys.stderr)
            time.sleep(2)
            continue
        resp.raise_for_status()
        read_failures = 0
        items = resp.json().get("value") or []
        newer = []
        for m in reversed(items):
            if m.get("messageType") != "message":
                continue
            sender = str(((m.get("from") or {}).get("user") or {}).get("id") or "")
            if sender.casefold() != agent_id.casefold():
                continue
            created = str(m.get("createdDateTime") or "")
            if not created:
                continue
            dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
            if dt > sent_dt:
                newer.append(m)
        if newer:
            current_ids = {str(m["id"]) for m in newer}
            if current_ids != seen_ids:
                seen_ids = current_ids
                collected = newer
                last_new_at = time.monotonic()
            elif last_new_at is not None:
                # If only 1 short ack line arrived so far, give the main turn time to finish;
                # once 2+ messages arrived (ack + final) or a single message settled after 25s, return.
                elapsed_since_last = time.monotonic() - last_new_at
                latest_text = plain_text((collected[-1].get("body") or {}).get("content") or "")
                looks_like_progress = bool(
                    re.search(r"(?:調べています|確認しています|探しています|計算しています|描いています|保存しています)[。.]?\s*$", latest_text)
                    or (len(collected) == 1 and len(latest_text) < 45 and "☺️" not in latest_text and "？" not in latest_text and "?" not in latest_text)
                )
                if not looks_like_progress and len(collected) >= 2 and elapsed_since_last >= settle_sec:
                    return collected
                if not looks_like_progress and elapsed_since_last >= 8.0:
                    return collected
                if elapsed_since_last >= 65.0:
                    return collected
        time.sleep(3.0)
    if collected:
        return collected
    raise TimeoutError(f"No agent reply arrived in chat {chat_id} within {timeout_sec}s.")


def wait_hub_turn(
    dv_url: str,
    dv_token: str,
    prefix: str,
    agent_key: str,
    sent_iso: str,
    natural_prompt: str,
    *,
    conversation_id: str,
    timeout_sec: int = 90,
) -> dict[str, Any] | None:
    sent_dt = datetime.fromisoformat(sent_iso.replace("Z", "+00:00")) - timedelta(seconds=5)
    floor_iso = sent_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    deadline = time.monotonic() + timeout_sec
    headers = {"Authorization": f"Bearer {dv_token}", "Accept": "application/json"}
    entity = f"{prefix}_evalturns"
    conversation_key = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()[:40]
    while time.monotonic() < deadline:
        resp = requests.get(
            f"{dv_url.rstrip('/')}/api/data/v9.2/{entity}",
            headers=headers,
            params={
                "$select": (f"{prefix}_name,{prefix}_query,{prefix}_response,{prefix}_toolcalls,"
                            f"{prefix}_occurredon,{prefix}_operationid,{prefix}_runtimeversion"),
                "$filter": (f"{prefix}_agentkey eq '{agent_key}' and {prefix}_occurredon ge {floor_iso}"
                            f" and {prefix}_conversationkey eq '{conversation_key}'"),
                "$orderby": f"{prefix}_occurredon desc",
                "$top": 10,
            },
            timeout=30,
        )
        resp.raise_for_status()
        matches = [
            row for row in resp.json()["value"]
            if str(row.get(f"{prefix}_query") or "").strip() == natural_prompt.strip()
        ]
        if len(matches) > 1:
            raise ValueError("Multiple Evaluation Hub turns match the same Teams conversation and prompt.")
        if matches:
            return matches[0]
        time.sleep(3.0)
    return None


def tool_names_from_hub(turn: dict[str, Any] | None, prefix: str, *, qualified: bool = False) -> list[str]:
    if not turn:
        return []
    raw = turn.get(f"{prefix}_toolcalls") or "[]"
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return []
    return [
        (f"{c['server']}-" if qualified and c.get("server") else "") + str(c.get("name") or "")
        for c in items if isinstance(c, dict) and c.get("success") is not False
    ]


def verify_work_identity_image(acc, *, team_graph: bool = False) -> None:
    prompt = ("チームのナレッジグラフを作成して。" if team_graph
              else "あなたの見えている世界を教えて")
    assert_natural_prompt(prompt)
    url = f"{GRAPH}/chats/{quote(acc.chat, safe='')}/messages"
    sent = acc.request(
        acc.graph, "POST", url, json={"body": {"contentType": "text", "content": prompt}},
    )
    if team_graph:
        verify_team_graph_reply(acc, sent["createdDateTime"])
    else:
        verify_work_identity_reply(acc, sent["createdDateTime"])


def monitoring_destination(acc):
    from autopilot_monitoring import ARM, LOGS, Destination, project_resource_id, select_connection

    cached = getattr(acc, "_harness_monitor_destination", None)
    if cached is not None:
        return cached
    with acc.auth.get_session(f"{ARM}/.default") as arm:
        connection = select_connection(arm, project_resource_id(acc.env))
        if connection is None:
            raise ValueError("No monitoring connection for Copilot Harness verification.")
        destination, _ = Destination.from_component(arm, connection["properties"]["target"])
    acc._harness_monitor_destination = destination
    return destination


def harness_evidence_complete(
    messages: list[str], expected_tools: list[str], *, bound_tools: tuple[str, ...] = (),
    exactly_once: tuple[str, ...] = (),
) -> bool:
    turns_started = Counter(message.removeprefix("Copilot SDK turn started: ")
                            for message in messages if message.startswith("Copilot SDK turn started: "))
    turns_completed = Counter(message.removeprefix("Copilot SDK turn completed: ")
                              for message in messages if message.startswith("Copilot SDK turn completed: "))
    if not turns_started or turns_started != turns_completed or any(count != 1 for count in turns_started.values()):
        return False
    patterns = [
        r"Copilot SDK tool: (\S+) call=([0-9a-f]{64})",
        r"Copilot SDK tool completed: (\S+) success=(?:True|False) call=([0-9a-f]{64})",
        r"Copilot Harness tool authorized: (\S+) call=([0-9a-f]{64})",
        r"Copilot Harness tool registered: (\S+) call=([0-9a-f]{64})",
    ]
    counters = [Counter(match.groups() for message in messages
                        if (match := re.fullmatch(pattern, message))) for pattern in patterns]
    started, completed, authorized, registered = counters
    if started != completed or any(count != 1 for count in started.values()):
        return False
    if any(count != 1 or started[key] != 1 for key, count in (authorized | registered).items()):
        return False
    successful = Counter(match.groups() for message in messages if (
        match := re.fullmatch(r"Copilot SDK tool completed: (\S+) success=True call=([0-9a-f]{64})", message)
    ))
    if any(authorized[key] != 1 for key in registered & successful):
        return False
    if authorized - registered:
        return False
    observed = Counter(name for name, _ in successful)
    guarded = Counter(name for name, _ in successful & authorized & registered)
    attempts = Counter(name for name, _ in started)
    return (not (Counter(expected_tools) - observed or Counter(bound_tools) - guarded)
            and all(attempts[name] == observed[name] == 1 for name in exactly_once))


def verify_harness_runtime(acc, turn: dict[str, Any] | None, *, bound_tools: tuple[str, ...] = (),
                           expected_messages: tuple[str, ...] = (), exactly_once: tuple[str, ...] = (),
                           timeout: int = 300) -> None:
    from autopilot_monitoring import LOGS

    if not turn or turn.get(f"{acc.prefix}_runtimeversion") != acc.runtime_version:
        raise ValueError("The natural Teams turn has no matching runtime version in Evaluation Hub.")
    tools = tool_names_from_hub(turn, acc.prefix, qualified=True)
    operation = str(turn.get(f"{acc.prefix}_operationid") or "")
    if not re.fullmatch(r"[a-fA-F0-9]{32}", operation):
        raise ValueError("The natural Teams turn has no verifiable operation ID.")
    destination = monitoring_destination(acc)
    outcome_filter = (
        " or Message in (" + ", ".join(json.dumps(message, ensure_ascii=False) for message in expected_messages) + ")"
        if expected_messages else ""
    )
    query = (
        f"AppTraces | where _ResourceId =~ {json.dumps(destination.component_id)} "
        f"and OperationId =~ {json.dumps(operation)} "
        "| where Message startswith 'Copilot SDK turn ' or Message startswith 'Copilot SDK tool' "
        f"or Message startswith 'Copilot Harness tool '{outcome_filter} | project Message"
    )
    deadline = time.monotonic() + timeout
    with acc.auth.get_session(f"{LOGS}/.default") as logs:
        while time.monotonic() < deadline:
            response = logs.get(f"{LOGS}/v1/workspaces/{destination.workspace_guid}/query",
                                params={"query": query}, timeout=60)
            response.raise_for_status()
            payload = response.json()
            tables = payload.get("tables") or []
            if payload.get("error") or len(tables) != 1:
                raise ValueError("Copilot Harness evidence lookup returned an incomplete result.")
            messages = [row[0] for row in tables[0].get("rows") or []]
            if (harness_evidence_complete(messages, tools, bound_tools=bound_tools, exactly_once=exactly_once)
                    and not (Counter(expected_messages) - Counter(messages))):
                return
            time.sleep(5)
    raise TimeoutError("The natural Teams turn has incomplete same-trace Copilot SDK evidence.")


def verify_work_identity_runtime(acc, started, finished, *, team_graph: bool) -> None:
    """Attribute this unmarked Teams turn to one unambiguous executing container."""
    from autopilot_monitoring import LOGS

    mode = "team-graph" if team_graph else "persona"
    destination = monitoring_destination(acc)
    start = started.isoformat()
    end = (finished + timedelta(seconds=10)).isoformat()
    query = (
        f"AppTraces | where _ResourceId =~ {json.dumps(destination.component_id)} "
        f"and TimeGenerated between (datetime({start}) .. datetime({end})) "
        f'and Message contains "Work visualization submitted" and Message contains "mode={mode} " '
        "| distinct OperationId"
    )
    deadline = time.monotonic() + 120
    with acc.auth.get_session(f"{LOGS}/.default") as logs:
        while time.monotonic() < deadline:
            response = logs.get(f"{LOGS}/v1/workspaces/{destination.workspace_guid}/query",
                                params={"query": query}, timeout=60)
            response.raise_for_status()
            payload = response.json()
            tables = payload.get("tables") or []
            if payload.get("error") or len(tables) != 1:
                raise ValueError("Visualization trace lookup returned an incomplete result.")
            rows = tables[0].get("rows") or []
            if len(rows) > 1:
                raise ValueError("Multiple visualization traces match the turn; runtime is ambiguous.")
            if rows:
                trace_id = str(rows[0][0])
                if not re.fullmatch(r"[a-fA-F0-9]{32}", trace_id):
                    raise ValueError("Visualization trace identifier is invalid.")
                generated_query = (
                    f"AppTraces | where _ResourceId =~ {json.dumps(destination.component_id)} "
                    f"and OperationId =~ {json.dumps(trace_id)} "
                    'and Message contains "Work persona generated:" and Message contains "audit_passed=true" '
                    "| count"
                )
                if not team_graph:
                    response = logs.get(f"{LOGS}/v1/workspaces/{destination.workspace_guid}/query",
                                        params={"query": generated_query}, timeout=60)
                    response.raise_for_status()
                    generated = response.json()
                    generated_tables = generated.get("tables") or []
                    if generated.get("error") or len(generated_tables) != 1:
                        raise ValueError("Image generation evidence lookup returned an incomplete result.")
                    if not generated_tables[0].get("rows") or generated_tables[0]["rows"][0][0] != 1:
                        time.sleep(5)
                        continue
                runtime_query = (
                    f"AppDependencies | where _ResourceId =~ {json.dumps(destination.component_id)} "
                    f"and OperationId =~ {json.dumps(trace_id)} "
                    '| where tostring(Properties["gen_ai.operation.name"]) == "invoke_agent" '
                    '| distinct runtime=tostring(Properties["microsoft.gen_ai.main_agent.id"])'
                )
                response = logs.get(f"{LOGS}/v1/workspaces/{destination.workspace_guid}/query",
                                    params={"query": runtime_query}, timeout=60)
                response.raise_for_status()
                result = response.json()
                result_tables = result.get("tables") or []
                if result.get("error") or len(result_tables) != 1:
                    raise ValueError("Container runtime lookup returned an incomplete result.")
                runtimes = {row[0] for row in result_tables[0].get("rows") or [] if row[0]}
                if runtimes:
                    if runtimes != {f"{acc.env['AGENT_NAME']}:{acc.runtime_version}"}:
                        raise ValueError("The Teams turn ran on a different or ambiguous container version.")
                    required_tool = getattr(acc, "required_copilot_tool", "")
                    if required_tool:
                        tool_query = (
                            f"AppTraces | where _ResourceId =~ {json.dumps(destination.component_id)} "
                            f"and OperationId =~ {json.dumps(trace_id)} "
                            f"| where Message startswith {json.dumps(f'Copilot SDK tool: {required_tool} call=')} "
                            f"or Message startswith {json.dumps(f'Copilot SDK tool completed: {required_tool} success=True call=')} "
                            f"or Message startswith {json.dumps(f'Copilot Harness tool authorized: {required_tool} call=')} "
                            f"or Message startswith {json.dumps(f'Copilot Harness tool registered: {required_tool} call=')} "
                            '| extend call_id=extract(@"call=([0-9a-f]{64})$", 1, Message) '
                            "| summarize start=countif(Message startswith 'Copilot SDK tool:'), "
                            "completed=countif(Message startswith 'Copilot SDK tool completed:'), "
                            "authorized=countif(Message startswith 'Copilot Harness tool authorized:'), "
                            "registered=countif(Message startswith 'Copilot Harness tool registered:') by call_id "
                            "| summarize total_started=sum(start), total_completed=sum(completed), "
                            "matched=countif(isnotempty(call_id) and start == 1 and completed == 1 "
                            "and authorized == 1 and registered == 1)"
                        )
                        response = logs.get(f"{LOGS}/v1/workspaces/{destination.workspace_guid}/query",
                                            params={"query": tool_query}, timeout=60)
                        response.raise_for_status()
                        evidence = response.json()
                        tables = evidence.get("tables") or []
                        if evidence.get("error") or len(tables) != 1:
                            raise ValueError("Copilot SDK tool evidence lookup returned an incomplete result.")
                        if tables[0].get("rows") != [[1, 1, 1]]:
                            time.sleep(5)
                            continue
                        print(f"Copilot SDK: {required_tool} started and completed once on the delivery trace.")
                    print(f"Executing container: version {acc.runtime_version}; "
                          + ("HTML graph runtime confirmed." if team_graph else "generated background confirmed."))
                    return
            time.sleep(5)
    raise TimeoutError("The Teams turn could not be attributed to an executing container version.")


def verify_team_graph_reply(acc, sent_at: str) -> None:
    from test_first_stage import graph_time, onedrive_links

    url = f"{GRAPH}/chats/{quote(acc.chat, safe='')}/messages"
    started = graph_time(sent_at)
    deadline = time.monotonic() + acc.timeout
    while time.monotonic() < deadline:
        replies = [
            item for item in acc.request(acc.graph, "GET", url, params={"$top": 30})["value"]
            if ((item.get("from") or {}).get("user") or {}).get("id") == acc.agent
            and item.get("createdDateTime") and graph_time(item["createdDateTime"]) > started
        ]
        matches = [(item, link) for item in replies for label, link in onedrive_links(item)
                   if label == "チームのナレッジグラフ.html"]
        if matches:
            if len(matches) != 1:
                raise ValueError("Expected one unambiguous HTML graph link.")
            verify_team_graph_document(acc, *matches[0], started=started)
            return
        if any("可視化できませんでした" in plain_text((item.get("body") or {}).get("content") or "")
               for item in replies):
            raise ValueError("The agent reported graph generation failure.")
        time.sleep(acc.poll)
    raise TimeoutError("No knowledge graph HTML link arrived in Teams.")


def verify_team_graph_document(
    acc, item: dict[str, Any], link: str, *, started: datetime | None = None,
) -> None:
    import base64

    finished = datetime.fromisoformat(item["createdDateTime"].replace("Z", "+00:00"))
    if getattr(acc, "runtime_version", ""):
        runtime_started = started or (finished - timedelta(minutes=3))
        verify_work_identity_runtime(acc, runtime_started, finished, team_graph=True)
    if not acc.use_work_iq:
        raise ValueError(
            "HTML verification requires the requester's existing Work IQ delegated read; "
            "Graph permission errors must not be bypassed."
        )
    token = "u!" + base64.urlsafe_b64encode(link.encode()).decode().rstrip("=")
    content = acc.work_iq_document(
        token, "team-knowledge-graph", "users",
        filename="チームのナレッジグラフ.html",
        allow_filename_mismatch=True,
    )
    document = content.decode("utf-8-sig")
    data = re.search(r'<script id="graph-data" type="application/json">(.*?)</script>', document, re.S)
    if (not data or 'addEventListener("click"' not in document or 'addEventListener("input"' not in document
            or 'id="questions"' not in document):
        raise ValueError("Delivered file is not an interactive graph.")
    payload = json.loads(data.group(1))
    if ("ナレッジグラフ" not in str(payload.get("title") or "")
            or not payload.get("people") or not payload.get("references") or not payload.get("links")):
        raise ValueError("Delivered graph contains no evidence-linked person/topic associations.")
    if "statements" not in payload or 'id="filters"' not in document or 'id="zoom-in"' not in document:
        raise ValueError("Delivered graph does not include the expected evidence nodes and controls.")
    print(f"Knowledge graph: requester retrieved HTML via Work IQ ({len(content)} bytes); "
          f"{len(payload['people'])} people, {len(payload['links'])} evidence-linked associations.")


def verify_latest_team_graph(acc) -> None:
    from test_first_stage import onedrive_links

    url = f"{GRAPH}/chats/{quote(acc.chat, safe='')}/messages"
    replies = [
        item for item in acc.request(acc.graph, "GET", url, params={"$top": 30})["value"]
        if ((item.get("from") or {}).get("user") or {}).get("id") == acc.agent
    ]
    matches = [(item, link) for item in replies for label, link in onedrive_links(item)
               if label == "チームのナレッジグラフ.html"]
    if not matches:
        raise ValueError("No delivered team knowledge graph was found in the existing owner chat.")
    latest = max(matches, key=lambda match: match[0].get("createdDateTime") or "")
    verify_team_graph_document(acc, *latest)


def verify_persona_photo(acc) -> None:
    import io
    from PIL import Image, ImageChops, ImageOps, ImageStat

    image = getattr(acc, "last_image_bytes", b"")
    if not image:
        raise ValueError("The received image bytes were not retained for photo verification.")
    response = acc.directory.get(f"{GRAPH}/users/{quote(acc.agent, safe='')}/photo/$value", timeout=60)
    response.raise_for_status()
    with Image.open(io.BytesIO(response.content)) as source:
        expected = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGB"), (384, 416))
    left, top = 576 + (384-expected.width)//2, 176 + (416-expected.height)//2
    with Image.open(io.BytesIO(image)) as actual:
        crop = actual.convert("RGB").crop((left+3, top+3, left+expected.width-3, top+expected.height-3))
    error = max(ImageStat.Stat(ImageChops.difference(
        crop, expected.crop((3, 3, expected.width-3, expected.height-3)),
    )).rms)
    if error > 10:
        raise ValueError(f"The central image does not preserve the actual Entra photo (RMS {error:.3f}).")
    print(f"Central Entra photo: RMS {error:.3f}, full-aspect preserved.")
    artifacts = getattr(acc, "work_image_artifact_dir", None)
    if artifacts:
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "world-image.jpg").write_bytes(image)
        (artifacts / "photo-check.json").write_text(json.dumps({"rms": error}, indent=2), encoding="utf-8")


def verify_work_identity_reply(acc, sent_at: str, *, team_graph: bool = False) -> None:
    from test_first_stage import graph_time

    url = f"{GRAPH}/chats/{quote(acc.chat, safe='')}/messages"
    started = graph_time(sent_at)
    deadline = time.monotonic() + acc.timeout
    final_at = None
    while time.monotonic() < deadline:
        replies = {
            item["id"]: item for item in acc.request(acc.graph, "GET", url, params={"$top": 30})["value"]
            if ((item.get("from") or {}).get("user") or {}).get("id") == acc.agent
            and item.get("createdDateTime") and graph_time(item["createdDateTime"]) > started
        }
        captions = []
        for item in replies.values():
            text = plain_text((item.get("body") or {}).get("content") or "")
            expected_title = "チームのナレッジグラフ" if team_graph else "仕事のインフォグラフィック"
            if expected_title in text and "調査対象：Teams" in text and "根拠" in text:
                captions.append(item)
            elif re.search(
                "できませんでした|作れなかった|まだ作っていません|"
                "画像生成に失敗|図はまだ送っていません|利用上限に達しました|"
                "図の作成は保留|自動再送はしません|止めています|作成を止めました|画像は送っていません", text,
            ):
                raise ValueError("The agent returned a failure instead of a work identity image.")
        if captions:
            if final_at is None:
                final_at = time.monotonic()
            if time.monotonic() - final_at < 5:
                time.sleep(acc.poll)
                continue
            if len(captions) != 1:
                raise ValueError("Expected one work identity image, not multiple captions.")
            images = {key: image for key, item in replies.items() if (image := acc.image_in_message(item))}
            if not images:
                time.sleep(acc.poll)
                continue
            if len(images) != 1:
                raise ValueError("Expected exactly one decodable Teams image.")
            image = next(iter(images.values()))
            if (image["format"], image["width"], image["height"]) != ("JPEG", 1536, 1024):
                raise ValueError("The received Teams image did not match the full-resolution generated whiteboard.")
            result_ids = {captions[0]["id"], *images}
            updates = sorted(
                (graph_time(item["createdDateTime"]), plain_text((item.get("body") or {}).get("content") or ""))
                for key, item in replies.items() if key not in result_ids
            )
            progress = [when for when, _ in updates]
            finished = max(graph_time(replies[key]["createdDateTime"]) for key in result_ids)
            if progress and (progress[0] - started).total_seconds() < 55:
                raise ValueError("The work image request was interrupted by an unnecessary early message.")
            timeline = [started, *progress, finished]
            if any((b - a).total_seconds() > 65 for a, b in zip(timeline, timeline[1:])):
                raise ValueError("More than one minute elapsed between visible Teams updates.")
            minimum = getattr(acc, "min_progress_updates", 0)
            if minimum and (len(progress) < minimum or len({text for _, text in updates if text}) < minimum):
                raise ValueError(f"Fewer than {minimum} distinct work-stage updates were visible in Teams.")
            if getattr(acc, "runtime_version", ""):
                verify_work_identity_runtime(acc, started, finished, team_graph=team_graph)
            verify_persona_photo(acc)
            print(f"Work identity: 1 JPEG (1536x1024), {len(progress)} progress message(s), "
                  f"elapsed {(finished - started).total_seconds():.1f}s.")
            return
        time.sleep(acc.poll)
    raise TimeoutError("No generated work identity image arrived in Teams.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--runtime-version", default="")
    parser.add_argument("--require-copilot-tool", default="",
                        help="Require this SDK tool's start and success on the same visualization delivery trace")
    parser.add_argument("--collaborator-name", default="", help="Optional colleague display/first name for task & share test")
    parser.add_argument("--collaborator-auth-record", type=Path, help="Optional cached auth_record json path for dual-user natural sharing E2E")
    parser.add_argument("--sharing-only", action="store_true", help="Run only Scenario 4 (natural command-free owner-approved sharing)")
    parser.add_argument("--work-identity-only", action="store_true", help="Request one work identity image in ordinary Teams conversation")
    parser.add_argument("--team-graph-only", action="store_true", help="Request one team knowledge graph in ordinary Teams conversation")
    parser.add_argument("--verify-latest-team-graph", action="store_true",
                        help="Verify the latest already-delivered graph without sending another Teams message")
    parser.add_argument("--artifact-dir", type=Path, help="Local private directory for the received work image; never commit")
    parser.add_argument("--min-progress-updates", type=int, default=0,
                        help="Require this many distinct Teams stage updates in a naturally long image request")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if sum((args.work_identity_only, args.team_graph_only, args.sharing_only, args.verify_latest_team_graph)) > 1:
        parser.error("Choose only one scenario selector")
    if args.min_progress_updates < 0 or (args.min_progress_updates and not args.work_identity_only):
        parser.error("--min-progress-updates requires a nonnegative count and --work-identity-only")
    if args.require_copilot_tool and (
        not args.runtime_version or not (args.work_identity_only or args.team_graph_only)
        or not re.fullmatch(r"[A-Za-z0-9_-]+", args.require_copilot_tool)
    ):
        parser.error("--require-copilot-tool needs a tool name, --runtime-version and a new visualization scenario")

    if not args.execute:
        if args.work_identity_only or args.team_graph_only or args.verify_latest_team_graph:
            print("Plan: verify the latest delivered requester-accessible HTML graph without posting another request."
                  if args.verify_latest_team_graph else
                  "Plan: send one natural request and verify the "
                  + ("requester-accessible HTML graph." if args.team_graph_only else
                     "generated Teams image and real central photo."))
            return 0
        print(
            "Plan: natural Teams conversations without test IDs or tool hints:\n"
            "  1) Natural team member question\n"
            "  2) Entrusted task: overall flow check ('こんな流れでいいですか？') -> 'いいよ！' -> autonomous execution -> topic switch -> natural recall -> close\n"
            "  3) Live Skill adjustment from Teams chat (confirmation-policy -> autonomous -> immediate task intake -> restore plan-once)\n"
            "  4) Natural owner-approved document sharing (when collaborator account is supplied)"
        )
        return 0

    if not args.runtime_version:
        parser.error("--execute requires --runtime-version for same-trace Copilot Harness verification")
    if args.sharing_only and not args.collaborator_auth_record:
        parser.error("--sharing-only requires a consenting collaborator's existing authentication record")
    if args.collaborator_auth_record and not args.collaborator_auth_record.is_file():
        parser.error("The collaborator authentication record does not exist")
    from check_copilot_harness import require_project

    require_project(args.env.resolve().parent)
    env = load_env_dict(args.env)
    os.environ.update(env)
    repo_root = args.env.resolve().parent
    scripts_dir = Path(__file__).resolve().parent
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    from run_first_stage import skill_root

    root = skill_root(repo_root)
    sys.path.insert(0, str(root / "scripts"))
    std_scripts = root.parent / "standard" / "scripts"
    sys.path.insert(0, str(std_scripts))
    import auth_helper  # type: ignore
    from test_first_stage import Acceptance

    acc = Acceptance(env, auth_helper, timeout=660 if args.work_identity_only else 300)
    acc.runtime_version = args.runtime_version
    acc.required_copilot_tool = args.require_copilot_tool or (
        "create_work_visualization"
        if args.work_identity_only or args.team_graph_only or args.verify_latest_team_graph else ""
    )
    acc.work_image_artifact_dir = args.artifact_dir
    acc.min_progress_updates = args.min_progress_updates
    acc.connect(require_skills=False)
    if args.work_identity_only:
        verify_work_identity_image(acc)
        return 0
    if args.team_graph_only:
        verify_work_identity_image(acc, team_graph=True)
        return 0
    if args.verify_latest_team_graph:
        verify_latest_team_graph(acc)
        return 0
    owner_chat = acc.chat
    prefix = acc.prefix
    agent_key = acc.key
    agent_id = acc.agent
    dv_url = env["DATAVERSE_URL"]

    manager_raw = env.get("TEAM_SHARING_MANAGER_QUERY", "").strip()
    manager_label = manager_raw.split("@")[0].split()[-1] if manager_raw else "マネージャー"
    collab_label = args.collaborator_name.strip()

    results: dict[str, Any] = {
        "status": "running",
        "runtimeVersionExpected": args.runtime_version,
        "scenarios": [],
    }
    dv_token = acc.dv.headers["Authorization"].removeprefix("Bearer ").strip()

    def verify_sent_turn(sent: dict, prompt: str, chat: str, *, bound_tools: tuple[str, ...] = ()) -> list[str]:
        hub = wait_hub_turn(
            dv_url, dv_token, prefix, agent_key, sent["createdDateTime"], prompt, conversation_id=chat,
        )
        verify_harness_runtime(acc, hub, bound_tools=bound_tools)
        return tool_names_from_hub(hub, prefix)

    def run_owner_turn(step: str, natural_message: str) -> tuple[str, list[str]]:
        assert_natural_prompt(natural_message)
        sent = acc.request(
            acc.graph,
            "POST",
            f"{GRAPH}/chats/{owner_chat}/messages",
            json={"body": {"contentType": "text", "content": natural_message}},
        )
        owner_token = acc.graph.headers["Authorization"].removeprefix("Bearer ").strip()
        replies = wait_agent_reply(owner_token, owner_chat, agent_id, sent["createdDateTime"])
        final_reply = plain_text((replies[-1].get("body") or {}).get("content") or "")
        tools = verify_sent_turn(sent, natural_message, owner_chat)
        results["scenarios"].append({
            "step": step,
            "prompt": natural_message,
            "replyPreview": final_reply[:260],
            "tools": tools,
        })
        print(f"[{step}] prompt={natural_message!r}\n  -> tools={tools}\n  -> reply={final_reply[:200]!r}\n")
        return final_reply, tools

    if not args.sharing_only:
        # Scenario 1: Natural team roster question (no "Work IQ", no "directReports", no test ID)
        s1_prompt = f"{manager_label}さんのチームって、今誰がいるんだっけ？メンバーを教えて！"
        s1_reply, s1_tools = run_owner_turn("1-natural-team-question", s1_prompt)
        if "search_company_people" not in s1_tools:
            raise RuntimeError(f"Expected employee lookup tool on natural team question, got {s1_tools}")

        # Scenario 2: Entrusted task with 1-time overall flow check -> casual 'いいよ！' -> autonomous execution -> topic change -> recall -> complete
        if collab_label:
            s2_ask = (
                f"来週のレビューに向けて、{collab_label}さんに「先ほどの設計ドキュメントで見づらい箇所がなかったか」を"
                "一言聞いておいて、返事が来たら私に教えてもらえる？忘れないように預かって進めてほしいな！"
            )
        else:
            s2_ask = "来週の設計レビューまでに確認すべき論点リストを整理して進めていきたいんだけど、この件忘れないように預かって進めてもらえる？"

        s2_plan_reply, s2_plan_tools = run_owner_turn("2a-entrusted-flow-check", s2_ask)
        assert_plan_once(s2_plan_reply, s2_plan_tools)
        s2_go_reply, s2_go_tools = run_owner_turn("2b-casual-ok-go-ahead", "いいよ！その流れでお願い☺️")
        if "accept_entrusted_task" not in s2_go_tools:
            raise RuntimeError(f"Expected accept_entrusted_task after casual 'いいよ！', got {s2_go_tools}")
        if collab_label and "send_colleague_teams_message" not in s2_go_tools:
            raise RuntimeError(f"Expected send_colleague_teams_message to succeed without re-asking, got {s2_go_tools}")
        if collab_label and "teams.microsoft.com/l/" in s2_go_reply:
            raise RuntimeError("Reply leaked inaccessible 1:1 Teams chat URL to requester.")

        # Topic switch (casual small talk)
        run_owner_turn("2c-unrelated-smalltalk", "あ、全然別の話なんだけど、午後に少し集中が切れたときのおすすめのリフレッシュ方法ある？")

        # Natural recall without saying "durable ledger" or "task ID"
        s2_recall_reply, _ = run_owner_turn("2d-natural-recall", "ところで、さっきお願いして預かってもらってるレビューの件って今どんな状況だっけ？")
        if "レビュー" not in s2_recall_reply and (not collab_label or collab_label not in s2_recall_reply):
            raise RuntimeError(f"Agent did not recall the entrusted review task after topic switch: {s2_recall_reply}")

        # Natural completion
        _, s2_done_tools = run_owner_turn("2e-natural-complete", "ありがとう！さっきのレビュー確認の件、ちょうど口頭で話せて解決したから完了にしておいて大丈夫だよ👍")
        if "update_entrusted_task" not in s2_done_tools:
            raise RuntimeError(f"Expected update_entrusted_task on natural completion, got {s2_done_tools}")

        # Scenario 3: Live Skill adjustment from Teams chat without code changes -> immediate autonomous intake -> restore default
        _, s3_tune_tools = run_owner_turn(
            "3a-chat-skill-tune-autonomous",
            "これからは、依頼を預かるときに事前確認は省いて、最初からすぐ預かって進めるようにしてもらえる？",
        )
        if "update_confirmation_skill" not in s3_tune_tools:
            raise RuntimeError(f"Expected update_confirmation_skill from natural chat instruction, got {s3_tune_tools}")

        _, s3_auto_tools = run_owner_turn(
            "3b-autonomous-immediate-intake",
            "次の金曜の定例で話すテーマ案を3つ考えておく件、忘れないように預かっておいて！",
        )
        if "accept_entrusted_task" not in s3_auto_tools:
            raise RuntimeError(f"Expected immediate 1-turn accept_entrusted_task in autonomous skill mode, got {s3_auto_tools}")

        _, s3_restore_tools = run_owner_turn(
            "3c-restore-default-skill-and-close",
            "やっぱり確認の度合いを元に戻してくれる？ 依頼を預かるときは最初に一度だけ流れを聞いてね。",
        )
        if "update_confirmation_skill" not in s3_restore_tools:
            raise RuntimeError(f"Expected update_confirmation_skill when restoring default style, got {s3_restore_tools}")
        _, s3_close_tools = run_owner_turn(
            "3d-close-autonomous-task", "さっきの金曜定例のテーマ案の件、もう整理できたから完了にしておいてね。",
        )
        if "update_entrusted_task" not in s3_close_tools:
            raise RuntimeError("The task created in autonomous mode was not closed.")

    # Scenario 4: Natural command-free owner-approved sharing when collaborator auth record is supplied
    if args.collaborator_auth_record and args.collaborator_auth_record.is_file():
        import base64
        import subprocess

        rec_path = args.collaborator_auth_record.resolve()
        rec_json = json.loads(rec_path.read_text(encoding="utf-8"))
        cid = rec_json.get("clientId", "")
        uname = rec_json.get("username", "")
        base_stem = rec_path.stem.removesuffix(f"_{cid}") if cid and rec_path.stem.endswith(f"_{cid}") else rec_path.stem
        base_record = rec_path.with_name(f"{base_stem}{rec_path.suffix}") if cid and rec_path.stem.endswith(f"_{cid}") else rec_path
        sub_env = {**os.environ, "PP_AUTH_RECORD_PATH": str(base_record), "PP_AUTH_ACCOUNT": uname, "PP_AUTH_ALLOW_INTERACTIVE": "false"}
        code = (
            f"import sys; sys.path.insert(0, {str(std_scripts)!r}); "
            f"import auth_helper; print(auth_helper.get_token('https://graph.microsoft.com/.default', client_id={cid!r}))"
        )
        proc = subprocess.run([sys.executable, "-c", code], env=sub_env, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(f"Failed to acquire silent collaborator token: {proc.stderr}")
        collab_token = proc.stdout.strip().splitlines()[-1]
        collab_me = requests.get(f"{GRAPH}/me", headers={"Authorization": f"Bearer {collab_token}"}, timeout=20).json()
        collab_id = str(collab_me["id"])
        collab_upn = str(collab_me["userPrincipalName"])
        collab_chat = ensure_one_on_one_chat(collab_token, collab_id, agent_id)
        owner_token = acc.graph.headers["Authorization"].removeprefix("Bearer ").strip()

        doc_name = f"mt-review-notes-{datetime.now().strftime('%H%M%S')}.md"
        doc_bytes = "# MTレビュー議事メモ\n- 1速〜3速の回転落ち幅とシンクロ負荷の確認完了\n".encode("utf-8")
        up = requests.put(
            f"{GRAPH}/me/drive/root:/MolShareVerify/{doc_name}:/content",
            headers={"Authorization": f"Bearer {owner_token}", "Content-Type": "text/markdown"},
            data=doc_bytes,
            timeout=30,
        )
        up.raise_for_status()
        item = up.json()
        item_id = str(item["id"])
        web_url = str(item["webUrl"])

        requests.post(
            f"{GRAPH}/me/drive/items/{item_id}/invite",
            headers={"Authorization": f"Bearer {owner_token}", "Content-Type": "application/json"},
            json={"requireSignIn": True, "sendInvitation": False, "roles": ["read"], "recipients": [{"objectId": agent_id}]},
            timeout=30,
        ).raise_for_status()

        share_tok = "u!" + base64.urlsafe_b64encode(web_url.encode()).decode().rstrip("=")
        pre_check = requests.get(f"{GRAPH}/shares/{share_tok}/driveItem", headers={"Authorization": f"Bearer {collab_token}"}, timeout=20)
        if pre_check.status_code != 403:
            raise RuntimeError(f"Expected HTTP 403 before owner approval, got {pre_check.status_code}")

        owner_mark_iso = datetime.now(timezone.utc).isoformat()
        collab_ask = f"お疲れさまです！この資料見たいんだけど共有してもらえるかな？☺️ {web_url}"
        assert_natural_prompt(collab_ask)
        sent_collab = send_teams_message(collab_token, collab_chat, collab_ask)
        collab_ack = wait_agent_reply(collab_token, collab_chat, agent_id, sent_collab["createdDateTime"], settle_sec=3.0)
        collab_ack_text = plain_text((collab_ack[-1].get("body") or {}).get("content") or "")
        verify_sent_turn(sent_collab, collab_ask, collab_chat, bound_tools=("handle_sharing_command",))

        owner_notices = wait_agent_reply(owner_token, owner_chat, agent_id, owner_mark_iso, settle_sec=3.0)
        owner_notice_text = plain_text((owner_notices[-1].get("body") or {}).get("content") or "")
        if "共有してもいいですか？よかったらOKとか良いよって言ってくださいね" not in owner_notice_text:
            raise RuntimeError(f"Owner notice did not use natural warm confirmation phrase: {owner_notice_text}")
        if "共有承認 s-" in owner_notice_text:
            raise RuntimeError(f"Owner notice still demanded command syntax: {owner_notice_text}")

        requests.post(
            f"{GRAPH}/me/drive/items/{item_id}/invite",
            headers={"Authorization": f"Bearer {owner_token}", "Content-Type": "application/json"},
            json={"requireSignIn": True, "sendInvitation": False, "roles": ["read"], "recipients": [{"email": collab_upn}]},
            timeout=30,
        ).raise_for_status()

        collab_wait_iso = datetime.now(timezone.utc).isoformat()
        owner_casual_ok = "いいよ！☺️"
        assert_natural_prompt(owner_casual_ok)
        sent_owner_ok = send_teams_message(owner_token, owner_chat, owner_casual_ok)
        owner_done = wait_agent_reply(owner_token, owner_chat, agent_id, sent_owner_ok["createdDateTime"], settle_sec=3.0)
        owner_done_text = plain_text((owner_done[-1].get("body") or {}).get("content") or "")
        verify_sent_turn(sent_owner_ok, owner_casual_ok, owner_chat, bound_tools=("try_natural_owner_decision",))

        collab_deliv = wait_agent_reply(collab_token, collab_chat, agent_id, collab_wait_iso, settle_sec=3.0)
        collab_deliv_html = (collab_deliv[-1].get("body") or {}).get("content") or ""
        if web_url not in collab_deliv_html:
            raise RuntimeError(f"Delivered message to collaborator did not include document link: {collab_deliv_html}")

        post_check = requests.get(f"{GRAPH}/shares/{share_tok}/driveItem/content", headers={"Authorization": f"Bearer {collab_token}"}, timeout=20)
        if post_check.status_code != 200 or post_check.content != doc_bytes:
            raise RuntimeError(f"Collaborator could not read approved document: HTTP {post_check.status_code}")

        results["scenarios"].append({
            "step": "4-natural-owner-sharing-roundtrip",
            "collaboratorAsk": "お疲れさまです！この資料見たいんだけど共有してもらえるかな？☺️ <OneDrive URL>",
            "collabAck": collab_ack_text[:200],
            "ownerNoticePreview": owner_notice_text[:240],
            "ownerDecision": owner_casual_ok,
            "ownerDoneReply": owner_done_text[:200],
            "preApprovalHttp": 403,
            "postApprovalHttp": 200,
            "sameTraceHarness": True,
        })
        print(
            f"[4-natural-owner-sharing-roundtrip]\n"
            f"  -> Mol to collaborator: {collab_ack_text!r}\n"
            f"  -> Mol to owner: {owner_notice_text!r}\n"
            f"  -> Owner replied: {owner_casual_ok!r} -> {owner_done_text!r}\n"
            f"  -> Collaborator pre=403, post=200 (bytes match!)\n"
        )

    results["status"] = "passed"
    out_file = repo_root / "regression" / "natural-teammate-e2e-results.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ALL NATURAL E2E SCENARIOS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
