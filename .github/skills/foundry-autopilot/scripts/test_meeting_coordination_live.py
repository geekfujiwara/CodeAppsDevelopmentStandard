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
        required = {"both-available", "proposed", "approved", "workiq-probe-sent", "deadline-registered",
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--env", type=Path)
    parser.add_argument("--participant-env", type=Path, help="Local env for the separately consenting test participant.")
    parser.add_argument("--without-materials", action="store_true", help="Require Work IQ free/busy with no Graph assistance.")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-test-participants", action="store_true")
    args = parser.parse_args()
    materials = not args.without_materials
    if not args.execute:
        mode = "approved Graph-assisted free/busy and materials" if materials else "Work IQ free/busy without materials"
        print(f"Plan only: verify a one-shot Foundry routine, Work IQ probe, reply check and 180–300 s invite with {mode}.")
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
        require((env.get("MEETING_GRAPH_ASSIST_ENABLED", "").lower() == "true") == materials,
                "The planned acceptance case does not match the Graph assistance setting.")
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
                and (runtime_env.get("MEETING_GRAPH_ASSIST_ENABLED", "").lower() == "true") == materials,
                "The active template does not match the meeting mode of the acceptance case.")
        test = Acceptance(env, auth_helper)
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
