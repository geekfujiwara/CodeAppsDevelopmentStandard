#!/usr/bin/env python3
"""Verify a synthetic meeting across two approved delegated test accounts, never a real request."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from requests import RequestException, Session

from run_first_stage import approval, skill_root
from test_first_stage import Acceptance, GRAPH, GRAPH_SCOPE, LOGS, graph_time, onedrive_links, plain, require


def sender(message: dict) -> str:
    return ((message.get("from") or {}).get("user") or {}).get("id", "")


def wait_for(check, seconds: int) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(5)
    raise TimeoutError("The live meeting evidence did not arrive within its allotted time.")


def find_single(rows: list[dict], description: str) -> dict:
    require(len(rows) <= 1, f"Multiple test {description} were found.")
    return rows[0] if rows else {}


def fixture_window() -> tuple[datetime, datetime]:
    # Use a future weekday midpoint so the 3-minute deadline cannot cross the meeting start.
    start = datetime.now(timezone.utc).replace(hour=1, minute=0, second=0, microsecond=0) + timedelta(days=1)
    while start.weekday() > 4:
        start += timedelta(days=1)
    return start, start + timedelta(hours=4)


def first_probe_slot(probe: dict) -> tuple[datetime, datetime]:
    text = plain(probe["body"]["content"])
    match = re.search(
        r"候補です（([^）]+)）。\s*(?:1\.\s*)?"
        r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})–(\d{2}:\d{2})",
        text,
    )
    require(match is not None, "The probe does not show candidate 1 and its time zone.")
    zone, date, start, end = match.groups()
    start_at = datetime.fromisoformat(f"{date}T{start}").replace(tzinfo=ZoneInfo(zone))
    end_at = datetime.fromisoformat(f"{date}T{end}").replace(tzinfo=start_at.tzinfo)
    if end_at < start_at:
        end_at += timedelta(days=1)
    return start_at.astimezone(timezone.utc), end_at.astimezone(timezone.utc)


def event_slot(event: dict) -> tuple[datetime, datetime]:
    result = []
    for boundary in ("start", "end"):
        detail = event[boundary]
        require(detail["timeZone"] == "UTC", "Outlook did not return this event in UTC.")
        value = datetime.fromisoformat(detail["dateTime"])
        result.append(value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value)
    return result[0], result[1]


def routine_evidence(test: Acceptance, request_id: str, sent: datetime) -> dict:
    from publish_foundry_autopilot import FOUNDRY_SCOPE, ROUTINE_HEADERS

    name = f"meeting-deadline-{request_id}"
    project = test.env["FOUNDRY_PROJECT_ENDPOINT"].rstrip("/")
    with test.auth.get_session(FOUNDRY_SCOPE) as foundry:
        body = test.request(foundry, "GET", f"{project}/routines/{name}/runs",
                            params={"api-version": "v1"}, headers=ROUTINE_HEADERS, allow_redirects=False)
    require(not body.get("next_link"), "Routine run history is incomplete.")
    run = find_single(body["data"], "Foundry routine attempts")
    if not run:
        return {}
    due = datetime.fromtimestamp(run["scheduled_fire_at"], timezone.utc)
    require(run.get("attempt_source") == "timer_delivery" and run.get("trigger_type") == "timer"
            and run.get("trigger_name") == "deadline" and run.get("action_type") == "invoke_agent_invocations_api"
            and 180 <= (due - sent).total_seconds() < 181,
            "The invocation was not the native three-minute timer.")
    if run.get("phase") == "failed":
        code = run.get("error_status_code")
        http_status = f" (HTTP {code})" if type(code) is int and 400 <= code <= 599 else ""
        raise ValueError(f"The native Foundry timer could not complete its invocation{http_status}.")
    if run.get("phase") != "completed":
        return {}
    return {"routine": name, "foundryRunId": run["id"]}


def run(test: Acceptance, peer, peer_id: str, peer_name: str, peer_email: str, active: str,
        *, materials: bool) -> dict:
    start, end = fixture_window()
    agent_address = test.env["AGENT_UPN"].casefold()
    owner_address = test.env["AGENT_OWNER_UPN"].casefold()
    subject = f"Synthetic meeting {uuid.uuid4().hex[:12]}"

    def messages(session, url, after):
        return [
            row for row in test.collection(session, url, params={"$top": 50})
            if row.get("createdDateTime") and graph_time(row["createdDateTime"]) >= after
        ]

    def calendar_events(session):
        return test.collection(session, f"{GRAPH}/me/events",
                               params={"$filter": f"subject eq '{subject}'"},
                               headers={"Prefer": 'outlook.timezone="UTC"'})

    def participant_chats():
        return test.collection(peer, f"{GRAPH}/me/chats", params={
            "$filter": "chatType eq 'oneOnOne'", "$expand": "members", "$top": 25,
        })

    participant_chats()  # Check the peer's delegated Chat.Read before any Teams writes.
    require(not calendar_events(test.graph) and not calendar_events(peer),
            "A test event already matches the synthetic subject.")
    test.connect(require_skills=False)
    owner_messages = f"{GRAPH}/chats/{quote(test.chat, safe='')}/messages"

    def send(text):
        return test.request(test.graph, "POST", owner_messages,
                            json={"body": {"contentType": "text", "content": text}})

    print(f"Synthetic fixture subject={subject}", flush=True)
    since = datetime.now(timezone.utc)
    sent = send(
        f"{peer_name} さんとの30分の Teams 会議を調整してください。件名は「{subject}」。"
        f"候補の範囲は {start:%Y-%m-%d %H:%M}〜{end:%H:%M} UTC です。"
        + ("青い円と白い背景だけの検証用画像を生成し、会議資料として添付してください。" if materials else "")
    )
    proposed = wait_for(lambda: next((
        item for item in messages(test.graph, owner_messages, since)
        if sender(item) == test.agent and re.search(r"打診\s+m-[0-9a-f]{12}", plain(item["body"]["content"]))
    ), {}), 210)
    proposed_text = plain(proposed["body"]["content"])
    request_id = re.search(r"打診\s+(m-[0-9a-f]{12})", proposed_text)[1]
    require(subject in proposed_text, "The proposal does not identify this test's synthetic subject.")
    print(f"Synthetic fixture subject={subject} request={request_id}", flush=True)
    image = test.image(sent["createdDateTime"], proposed) if materials else None

    def peer_probe(after):
        chat = find_single([
            row for row in participant_chats() if row.get("chatType") == "oneOnOne"
            and {member.get("userId") for member in row.get("members", [])} == {peer_id, test.agent}
        ], "participant chats")
        if not chat:
            return {}
        url = f"{GRAPH}/chats/{quote(chat['id'], safe='')}/messages"
        return find_single([
            row for row in messages(peer, url, after) if sender(row) == test.agent
            and request_id in plain(row["body"]["content"]) and subject in plain(row["body"]["content"])
        ], "meeting probes")

    require(not peer_probe(since) and not calendar_events(test.graph) and not calendar_events(peer),
            "A proposal sent a probe or invite without approval.")
    approved_at = datetime.now(timezone.utc)
    command = f"打診 {request_id} 3分無返信なら候補1"
    send(command)
    probe = wait_for(lambda: peer_probe(approved_at), 90)
    slot = first_probe_slot(probe)
    require(start <= slot[0] < slot[1] <= end and slot[1] - slot[0] == timedelta(minutes=30),
            "Candidate 1 is outside the requested window or is not 30 minutes long.")
    at = graph_time(probe["createdDateTime"])
    deadline = at + timedelta(minutes=3)
    # Submit the same approval again; later read-back must still find only one probe and invite.
    send(command)
    require(not calendar_events(test.graph) and not calendar_events(peer),
            "An invite appeared before the three-minute deadline.")

    def invited():
        if (datetime.now(timezone.utc) >= deadline and not routine_evidence(test, request_id, at)):
            return {}
        return find_single(calendar_events(peer), "participant calendar invitations")

    event = wait_for(invited, 320)
    created = graph_time(event["createdDateTime"])
    require(deadline <= created <= deadline + timedelta(minutes=2),
            "The invitation was not created in the 3-minute deadline window.")
    require(not event.get("isCancelled") and event.get("isOnlineMeeting") is True
            and event["organizer"]["emailAddress"]["address"].casefold() == agent_address
            and {entry["emailAddress"]["address"].casefold() for entry in event["attendees"]}
            == {owner_address, peer_email},
            "The invite organizer, attendees, or Teams meeting data did not match the test.")
    owner_event = wait_for(lambda: find_single(calendar_events(test.graph), "requester calendar invitations"), 60)
    require(event_slot(event) == slot == event_slot(owner_event) and event["iCalUId"] == owner_event["iCalUId"],
            "The two Outlook copies do not refer to the same invite for candidate 1.")
    links = onedrive_links(event)
    require(len(links) == int(materials), "The number of OneDrive material links does not match the test.")
    if image is not None:
        share = "u!" + base64.urlsafe_b64encode(links[0][1].encode()).decode().rstrip("=")
        for session in (test.graph, peer):
            item = test.request(session, "GET", f"{GRAPH}/shares/{share}/driveItem",
                                headers={"Prefer": "redeemSharingLinkIfNecessary"})
            require(item.get("name", "").startswith(f"meeting-{request_id}-"), "The linked file is not bound to this run.")
            download = item["@microsoft.graph.downloadUrl"]
            host = urlsplit(download)
            require(host.scheme == "https" and bool(host.hostname) and host.hostname.endswith(".sharepoint.com"),
                    "The material download URL is not a trusted OneDrive host.")
            with Session() as anonymous_download:
                response = anonymous_download.get(download, allow_redirects=False, timeout=60)
                response.raise_for_status()
                require(response.status_code == 200 and hashlib.sha256(response.content).hexdigest() == image["sha256"],
                        "The participant did not retrieve the exact image bytes shown in Teams.")
    require(bool(peer_probe(approved_at)), "The final Teams read-back lost the original probe.")

    def stages():
        resource_id, workspace = test.trace_target()
        stem = f"Meeting coordination: request={request_id} version={active} "
        query = (f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
                 f"| where TimeGenerated >= datetime({since:%Y-%m-%dT%H:%M:%S}) "
                 f"| where Message startswith {json.dumps(stem)} | distinct Message")
        with test.auth.get_session(f"{LOGS}/.default") as logs:
            body = test.request(logs, "GET", f"{LOGS}/v1/workspaces/{workspace}/query", params={"query": query})
        require(not body.get("error"), "Application Insights returned a partial response.")
        required = {"both-available", "proposed", "approved", probe_stage(test.env), "deadline-registered",
                    "foundry-routine-delivered",
                    "workiq-replies-verified", "no-reply-verified",
                    "workiq-invite-verified", "invite-verified"}
        required |= ({"graph-free-busy-verified", "materials-verified"} if materials else {"workiq-free-busy-verified"})
        present = {row[0].removeprefix(stem).split()[0].removeprefix("stage=")
                   for row in body["tables"][0]["rows"] if row[0].endswith("outcome=verified")}
        return {"stages": sorted(required)} if required <= present else {}

    native_timer = wait_for(lambda: routine_evidence(test, request_id, at), 120)
    result = wait_for(stages, 300)
    def hub_evidence():
        p = test.prefix
        rows = test.hub("evalturns",
                        f"{p}_agentkey eq '{test.key}' and {p}_query eq 'Meeting coordination: {request_id}'")
        states = {row.get(f"{p}_response") for row in rows
                  if row.get(f"{p}_runtimeversion") == active}
        required = {"proposed", "deadline-registered", "invite-verified"}
        return {"hubStages": sorted(required)} if required <= states else {}

    hub_result = wait_for(hub_evidence, 120)
    require(len(calendar_events(test.graph)) == len(calendar_events(peer)) == 1 and bool(peer_probe(approved_at)),
            "The final read-back did not find exactly one probe and one invite per account.")
    return {
        **result, **hub_result, **native_timer, "request": request_id, "subject": subject, "runtime": active,
        "secondsAfterProbe": (created - at).total_seconds(),
        "cleanup": "Cancel the synthetic event, remove the test posts, and delete the test Foundry routine."
                   + (" Remove the named OneDrive material." if materials else ""),
    }


def manual_slots(text: str) -> list[list[str]]:
    zone = re.search(r"共通空き（([^）]+)）", text)
    require(zone is not None, "The manual proposal has no explicit time zone.")
    rows = re.findall(r"(?:^|\n)([1-3])\. (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})–(\d{2}:\d{2})", text)
    require(bool(rows) and [int(row[0]) for row in rows] == list(range(1, len(rows) + 1)),
            "The manual proposal has no consecutive, exact candidates.")
    result = []
    for _, date, start, end in rows:
        boundaries = [datetime.fromisoformat(f"{date}T{value}").replace(tzinfo=ZoneInfo(zone[1]))
                      .astimezone(timezone.utc) for value in (start, end)]
        require(boundaries[1] - boundaries[0] == timedelta(minutes=30), "Unexpected candidate duration.")
        result.append([boundary.isoformat() for boundary in boundaries])
    return result


def manual_participant_name(participant: dict) -> str:
    name = str(participant.get("displayName") or "").strip()
    require(re.fullmatch(r"[\w .'-]{1,80}", name) is not None,
            "The participant needs a usable directory display name for Work IQ name search.")
    return name


def verify_manual_proposal_participant(text: str, email: str) -> None:
    require(re.search(rf"（{re.escape(email)}）との共通空き", text, re.IGNORECASE) is not None,
            "The proposed participant does not match the approved test account.")


def probe_stage(env: dict) -> str:
    return "graph-probe-sent" if env.get("MEETING_GRAPH_ASSIST_ENABLED", "").strip().lower() == "true" else "workiq-probe-sent"


def manual_run(test: Acceptance, peer_config: dict, active: str, target: Path, *, resume: bool) -> dict:
    """Two invocations with an actual human reply between them. Never impersonate the participant."""
    from work_iq_readiness import prepare_handoff

    peer_id = peer_config["MEETING_E2E_PARTICIPANT_ID"]
    peer_email = peer_config["MEETING_E2E_PARTICIPANT_EMAIL"].strip().casefold()
    require(peer_id not in {test.agent, test.env["AGENT_OWNER_ID"]}, "A distinct internal participant is required.")
    domains = {value.strip().casefold() for value in test.env["ORGANIZATION_INTERNAL_DOMAINS"].split(",")}
    require(re.fullmatch(r"[^@\s]+@[^@\s]+", peer_email) is not None
            and peer_email.rpartition("@")[2] in domains, "The participant must be in an approved internal domain.")
    prepare_handoff(target)
    via_graph = probe_stage(test.env) == "graph-probe-sent"
    path = target / ".mcp" / (f"meeting-manual-graph-v{active}-e2e.json" if via_graph else "meeting-manual-e2e.json")
    require(resume == path.exists(), "Use --resume only for the existing manual run; never overwrite/replay it.")
    binding = {"agent": test.agent, "owner": test.env["AGENT_OWNER_ID"], "participant": peer_id,
               "participantEmail": peer_email, "runtime": active}
    state = json.loads(path.read_text(encoding="utf-8")) if resume else binding
    require(all(state.get(key) == value for key, value in binding.items()), "Manual test identity/version changed.")
    if resume:
        require(state.get("phase") == "awaiting-participant", "Manual run is completed or uncertain; inspect before retrying.")
        require(re.fullmatch(r"m-[0-9a-f]{12}", state.get("request", "")) is not None, "Invalid stored meeting request.")
        require(re.fullmatch(r"accept-[0-9a-f]{32}", state.get("runId", "")) is not None, "Invalid stored test marker.")
        require(state.get("subject") == state["runId"] + "-manual-proposal", "Invalid synthetic fixture subject.")
    test.connect()
    participant = test.request(test.directory, "GET", f"{GRAPH}/users/{quote(peer_id, safe='')}",
                               params={"$select": "id,displayName,mail,userPrincipalName"})
    require(participant.get("id") == peer_id and peer_email in {
        str(participant.get("mail") or "").casefold(),
        str(participant.get("userPrincipalName") or "").casefold(),
    }, "The participant ID and internal email do not refer to the same directory user.")
    if resume:
        require(test.chat == state["chat"], "Manual test conversation changed.")

    def save(phase: str) -> None:
        state["phase"] = phase
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def events() -> list[dict]:
        return test.collection(test.graph, f"{GRAPH}/me/events",
                               params={"$filter": f"subject eq '{state['subject']}'"},
                               headers={"Prefer": 'outlook.timezone="UTC"'})

    def send(text: str) -> dict:
        return test.request(test.graph, "POST", f"{GRAPH}/chats/{quote(test.chat, safe='')}/messages",
                            json={"body": {"contentType": "text", "content": text}})

    if not resume:
        peer_name = manual_participant_name(participant)
        start, end = fixture_window()
        state.update(runId=test.run_id, subject=test.run_id + "-manual-proposal", chat=test.chat,
                     startedAt=test.started_at.isoformat())
        require(not events(), "The synthetic event already exists.")
        save("proposing")
        result = test.case({
            "id": "manual-proposal", "tools": ["prepare_internal_meeting"], "skill": "meeting-coordination",
            "prompt": f"{peer_name} さんとの30分の Teams 会議を調整してください。件名は「{{marker}}」。"
                      f"範囲は {start:%Y-%m-%d %H:%M}〜{end:%H:%M} UTC。"
                      "資料なし。今は候補提示だけにして、まだ打診も招待もしないでください。",
        })
        turn = test.wait_turn(result["marker"])
        text = turn[f"{test.prefix}_response"]
        request = re.search(r"打診\s+(m-[0-9a-f]{12})", text)
        require(request is not None, "The meeting skill did not return an approval command.")
        verify_manual_proposal_participant(text, peer_email)
        state.update(request=request[1], slots=manual_slots(text), proposal=result)
        require(all(start <= moment_start < moment_end <= end
                    for moment_start, moment_end in (
                        tuple(datetime.fromisoformat(value) for value in slot) for slot in state["slots"]
                    )), "The proposed candidates do not match the requested test window.")
        require(not events(), "An invitation was created before approval.")
        save("sending-probe")
        sent = send(f"打診 {state['request']} 手動確認")
        def acknowledgement():
            rows = test.collection(test.graph, f"{GRAPH}/chats/{quote(test.chat, safe='')}/messages",
                                   params={"$top": 30})
            return find_single([
                row for row in rows if sender(row) == test.agent
                and graph_time(row["createdDateTime"]) >= graph_time(sent["createdDateTime"])
                and state["request"] in plain(row["body"]["content"])
                and "タイマー・無返信招待は使いません" in plain(row["body"]["content"])
            ], "manual mode acknowledgements")

        reply = wait_for(acknowledgement, 120)
        require("タイマー・無返信招待は使いません" in plain(reply["body"]["content"]),
                "The runtime did not acknowledge the timer-free mode.")
        require(not events(), "An invitation appeared before the participant replied.")
        save("awaiting-participant")
        return {"status": "awaiting-participant", "state": str(path),
                "instruction": f"The participant must reply '{state['request']} 1' in their Teams chat with the agent. "
                               "Then run the same command with --resume within the proposal's 15-minute validity.",
                "participantAuthenticationRequired": False}

    test.run_id = state["runId"]
    test.started_at = datetime.fromisoformat(state["startedAt"])
    require(not events(), "An invitation already exists; inspect it without resending the check.")
    save("checking-reply")
    sent = send(f"返信確認 {state['request']}")
    event = wait_for(lambda: find_single(events(), "manual meeting invitations"), 120)
    agent_address = test.env["AGENT_UPN"].casefold()
    owner_address = test.env["AGENT_OWNER_UPN"].casefold()
    require(not event.get("isCancelled") and event.get("isOnlineMeeting") is True
            and event["organizer"]["emailAddress"]["address"].casefold() == agent_address
            and {entry["emailAddress"]["address"].casefold() for entry in event["attendees"]}
            == {owner_address, peer_email}, "Unexpected organizer or attendees in manual invitation.")
    require([boundary.isoformat() for boundary in event_slot(event)] in state["slots"],
            "The invitation does not match an offered candidate.")
    require(graph_time(event["createdDateTime"]) >= graph_time(sent["createdDateTime"]),
            "The invitation predates the explicit reply check.")
    resource_id, workspace = test.trace_target()
    stem = f"Meeting coordination: request={state['request']} version={active} "
    query = (f"AppTraces | where _ResourceId =~ {json.dumps(resource_id)} "
             f"| where TimeGenerated >= datetime({test.started_at:%Y-%m-%dT%H:%M:%S}) "
             f"| where Message startswith {json.dumps(stem)} | distinct Message")
    required = {"proposed", "workiq-free-busy-verified", "manual-probe-sent", probe_stage(test.env),
                "workiq-replies-verified", "reply-verified", "workiq-invite-verified", "invite-verified"}

    def stages():
        with test.auth.get_session(f"{LOGS}/.default") as logs:
            body = test.request(logs, "GET", f"{LOGS}/v1/workspaces/{workspace}/query", params={"query": query})
        require(not body.get("error"), "Application Insights returned a partial manual-meeting result.")
        present = {row[0].removeprefix(stem).split()[0].removeprefix("stage=")
                   for row in body["tables"][0]["rows"] if row[0].endswith("outcome=verified")}
        require(not present & {"deadline-registered", "foundry-routine-delivered", "no-reply-verified"},
                "The manual test used an unexpected timer or no-reply path.")
        return {"stages": sorted(required)} if required <= present else {}

    result = wait_for(stages, 300)
    p = test.prefix

    def hub():
        rows = test.hub("evalturns",
                        f"{p}_agentkey eq '{test.key}' and {p}_query eq 'Meeting coordination: {state['request']}'")
        found = {row.get(f"{p}_response") for row in rows if row.get(f"{p}_runtimeversion") == active}
        return {"hubStages": sorted(found)} if {"proposed", "manual-probe-sent", "invite-verified"} <= found else {}

    result.update(wait_for(hub, 120))
    require(len(events()) == 1, "The final read-back did not find exactly one invitation.")
    state.update(result=result, eventId=event["id"])
    save("passed")
    return {"status": "passed", **result, "runtime": active, "request": state["request"],
            "cleanup": "Keep posts unless approved for deletion. Cancel only this synthetic event by exact ID. "
                       "No Foundry test routine was created. Participant-side visual acceptance remains manual."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--env", type=Path)
    parser.add_argument("--participant-env", type=Path, help="Local env for the separately consenting test participant.")
    parser.add_argument("--without-materials", action="store_true", help="Compatibility flag; materials are not supported.")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-test-participants", action="store_true")
    parser.add_argument("--manual-response", action="store_true", help="Human participant replies; no Foundry timer.")
    parser.add_argument("--resume", action="store_true", help="Check the human reply in the existing manual run.")
    args = parser.parse_args()
    materials = False
    if args.resume and not args.manual_response:
        parser.error("--resume requires --manual-response.")
    if not args.execute:
        print("Plan only: " + ("human reply and explicit requester check, Work IQ invite; no Foundry timer."
                              if args.manual_response else
                              "verify a one-shot Foundry routine, configured Teams probe, reply check and 180–300 s invite without materials."))
        return 0
    try:
        require(bool(args.confirm_test_participants and args.participant_env),
                "Use --participant-env and --confirm-test-participants for consenting test accounts only.")
        root = skill_root(args.target)
        sys.path.insert(0, str(root / "scripts"))
        from scaffold_ai_teammate import load_dotenv

        env = load_dotenv(args.env or args.target / ".env")
        peer_config = load_dotenv(args.participant_env)
        require(env.get("MEETING_COORDINATION_ENABLED") == "true", "The live meeting route is not enabled.")
        require(env.get("MEETING_GRAPH_ASSIST_ENABLED", "").strip().lower() in {"", "false", "true"},
                "MEETING_GRAPH_ASSIST_ENABLED must be true or false.")
        evidence = approval(args.target)
        require(env["AGENTIC_USER_ID"] == evidence["hiredUserId"], "The selected agent is not the hired test target.")
        os.environ.update(env)
        sys.path.insert(0, str(root.parent / "standard" / "scripts"))
        import auth_helper
        from publish_foundry_autopilot import foundry_request, latest_version_number

        base, name = env["FOUNDRY_PROJECT_ENDPOINT"].rstrip("/"), env["AGENT_NAME"]
        api = env.get("FOUNDRY_API_VERSION") or "2025-11-15-preview"
        version = str(latest_version_number(base, name, api))
        require(version.isdecimal(), "No active version was found.")
        active = foundry_request("GET", f"{base}/agents/{name}/versions/{version}?api-version={api}")
        runtime_env = active["definition"]["environment_variables"]
        require(active.get("status") == "active" and active["blueprint"]["client_id"] == evidence["blueprintClientId"]
                and runtime_env.get("MEETING_COORDINATION_ENABLED", "").lower() == "true"
                and runtime_env.get("MEETING_GRAPH_ASSIST_ENABLED", "").strip().lower() in {"", "false", "true"}
                and probe_stage(runtime_env) == probe_stage(env),
                "The active template does not match the meeting mode of the acceptance case.")
        if args.manual_response:
            require(runtime_env.get("MEETING_COORDINATION_MANUAL_ONLY", "").strip().lower() == "true",
                    "The manual test requires an active manual-only runtime; update it before sending requests.")
        else:
            require(runtime_env.get("MEETING_COORDINATION_MANUAL_ONLY", "").strip().lower() in {"", "false"},
                    "The timed test cannot run against a manual-only runtime.")
        test = Acceptance(env, auth_helper)
        test.runtime_version = version
        if args.manual_response:
            result = manual_run(test, peer_config, version, args.target.resolve(), resume=args.resume)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["status"] == "passed" else 2
        with Session() as peer:
            client_id = peer_config["TEAMS_E2E_GRAPH_CLIENT_ID"]
            require(client_id != env["TEAMS_E2E_GRAPH_CLIENT_ID"],
                    "The participant must use a separate delegated test client/cache.")
            peer.headers["Authorization"] = f"Bearer {auth_helper.get_token(GRAPH_SCOPE, client_id=client_id)}"
            participant = test.request(peer, "GET", f"{GRAPH}/me")
            identity, address = participant["id"], (participant.get("mail") or "").casefold()
            require(identity == peer_config["MEETING_E2E_PARTICIPANT_ID"]
                    and identity not in {env["AGENTIC_USER_ID"], env["AGENT_OWNER_ID"]}
                    and address == peer_config["MEETING_E2E_PARTICIPANT_EMAIL"].casefold(),
                    "The signed-in participant is not the separately approved internal test account.")
            print(json.dumps(run(test, peer, identity, participant["displayName"], address, version, materials=materials)))
    except (RequestException, KeyError, ValueError, TimeoutError) as error:
        response = error.response if isinstance(error, RequestException) else None
        detail = (f"HTTP {response.status_code}" if response is not None
                  else str(error) if type(error) in {ValueError, TimeoutError} else "")
        print(f"UNMEASURED: {type(error).__name__}. {detail}",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
