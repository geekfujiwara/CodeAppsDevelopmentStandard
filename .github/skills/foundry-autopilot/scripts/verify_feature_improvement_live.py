#!/usr/bin/env python3
"""Verify an existing owner Teams turn against one deployed Autopilot release.

This command never creates a chat, sends a message, restarts a session, or replays an action.
Keep working configurations and any supplementary business evidence in the deployment repository.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from azure.core.exceptions import ClientAuthenticationError
from requests import RequestException

from test_first_stage import Acceptance, GRAPH, GRAPH_SCOPE, escaped, graph_time, plain, require
from test_natural_teammate_e2e import load_env_dict, tool_names_from_hub, verify_harness_runtime


def verify_release(env: dict[str, str], version: str, digest: str) -> None:
    from publish_foundry_autopilot import FoundryRequestError, foundry_request, latest_version_number

    project = env["FOUNDRY_PROJECT_ENDPOINT"].rstrip("/")
    name = quote(env["AGENT_NAME"], safe="")
    api = env.get("FOUNDRY_API_VERSION") or "2025-11-15-preview"
    try:
        release = foundry_request("GET", f"{project}/agents/{name}/versions/{version}?api-version={api}")
        latest = latest_version_number(project, name, api)
    except FoundryRequestError as error:
        raise OSError(f"Foundry release metadata could not be read (HTTP {error.status_code}).") from error
    expected_image = f"{env['ACR_LOGIN_SERVER']}/{env['AGENT_IMAGE_NAME']}@{digest}"
    require(release.get("status") == "active" and release.get("digital_worker_type") == "m365"
            and (release.get("definition") or {}).get("image") == expected_image
            and str(latest) == version,
            "The active release does not match the pinned image digest.")


def utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Teams did not return a timezone-aware send time.")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def match_owner_turn(acc: Acceptance, message_id: str) -> tuple[dict, datetime]:
    route = f"{GRAPH}/chats/{quote(acc.chat, safe='')}/messages/{quote(message_id, safe='')}"
    message = acc.request(acc.graph, "GET", route)
    sender = ((message.get("from") or {}).get("user") or {}).get("id")
    prompt = plain((message.get("body") or {}).get("content") or "")
    require(message.get("id") == message_id and sender == acc.env["AGENT_OWNER_ID"]
            and bool(prompt) and not message.get("deletedDateTime") and not message.get("lastEditedDateTime"),
            "The supplied activity is not a verified, unedited owner message.")
    sent = graph_time(message["createdDateTime"])
    floor = utc_iso(sent - timedelta(seconds=5))
    ceiling = utc_iso(sent + timedelta(minutes=15))
    chat_key = hashlib.sha256(acc.chat.encode()).hexdigest()[:40]
    p = acc.prefix
    require(re.fullmatch(r"[a-z][a-z0-9_]*", p) is not None, "Invalid Evaluation Hub prefix.")
    expression = (
        f"{p}_agentkey eq '{escaped(acc.key)}' and {p}_source eq 'chat' and "
        f"{p}_conversationkey eq '{chat_key}' and {p}_occurredon ge {floor} and {p}_occurredon le {ceiling}"
    )
    deadline = time.monotonic() + acc.timeout
    while time.monotonic() < deadline:
        matches = [row for row in acc.hub("evalturns", expression) if plain(row.get(f"{p}_query") or "") == prompt]
        require(len(matches) <= 1, "Multiple Hub turns match this message; no result can be attributed safely.")
        if matches:
            return matches[0], sent
        time.sleep(acc.poll)
    raise TimeoutError("The exact owner turn was not found. Keep the existing message ID; do not resend to obtain evidence.")


def match_final_reply(acc: Acceptance, turn: dict, sent: datetime) -> str:
    expected = plain(turn.get(f"{acc.prefix}_response") or "")
    require(bool(expected), "The matching Hub turn has no final response.")
    ceiling = sent + timedelta(minutes=15)
    url = f"{GRAPH}/chats/{quote(acc.chat, safe='')}/messages"
    params = {
        "$orderby": "lastModifiedDateTime desc",
        "$filter": f"lastModifiedDateTime gt {utc_iso(sent)} and lastModifiedDateTime lt {utc_iso(ceiling)}",
        "$top": 50,
    }
    deadline = time.monotonic() + acc.timeout
    while time.monotonic() < deadline:
        matches = []
        for reply in acc.collection(acc.graph, url, params=params):
            sender = ((reply.get("from") or {}).get("user") or {}).get("id")
            received = reply.get("createdDateTime")
            if (sender != acc.agent or not received or not sent <= graph_time(received) < ceiling
                    or reply.get("deletedDateTime") or reply.get("lastEditedDateTime")):
                continue
            body = plain((reply.get("body") or {}).get("content") or "")
            if body == expected:
                matches.append(body)
        require(len(matches) <= 1, "Multiple final Teams replies match this Hub turn.")
        if matches:
            return matches[0]
        time.sleep(acc.poll)
    raise TimeoutError("No matching final Teams reply arrived in the evidence window.")


def verify_turn(acc: Acceptance, args: argparse.Namespace) -> dict:
    turn, sent_at = match_owner_turn(acc, args.message_id)
    require(str(turn.get(f"{acc.prefix}_runtimeversion")) == args.runtime_version,
            "Teams executed a different container version; release activation alone is not acceptance.")
    tools = Counter(tool_names_from_hub(turn, acc.prefix, qualified=True))
    expected = Counter(args.require_tool) | Counter(args.require_bound_tool) | Counter(args.exactly_once)
    require(not (expected - tools),
            "Expected successful SDK tool calls are missing.")
    body = match_final_reply(acc, turn, sent_at)
    for fragment in args.reply_contains:
        require(plain(fragment) in body, "The Teams reply did not contain a required outcome witness.")
    verify_harness_runtime(acc, turn, bound_tools=tuple(args.require_bound_tool),
                           expected_messages=tuple(args.trace_evidence),
                           exactly_once=tuple(args.exactly_once), timeout=acc.timeout)
    return {
        "status": "turn-verified",
        "runtimeVersion": args.runtime_version,
        "imageDigest": args.image_digest,
        "activityHash": hashlib.sha256(args.message_id.encode()).hexdigest(),
        "successfulToolCount": sum(tools.values()),
        "expectedReplyChecks": len(args.reply_contains),
        "expectedTraceChecks": len(args.trace_evidence),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--message-id", required=True, help="The original owner message, not a resubmission.")
    parser.add_argument("--runtime-version", required=True)
    parser.add_argument("--image-digest", required=True)
    parser.add_argument("--require-tool", action="append", default=[])
    parser.add_argument("--require-bound-tool", action="append", default=[])
    parser.add_argument("--exactly-once", action="append", default=[])
    parser.add_argument("--reply-contains", action="append", default=[])
    parser.add_argument("--trace-evidence", action="append", default=[],
                        help="A fixed, sanitized result message emitted after semantic or artifact read-back.")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--execute", action="store_true", help="Perform the read-only verification.")
    args = parser.parse_args(argv)
    if (re.fullmatch(r"\d{1,40}", args.message_id) is None or re.fullmatch(r"[1-9]\d*", args.runtime_version) is None
            or re.fullmatch(r"sha256:[a-f0-9]{64}", args.image_digest) is None or not 1 <= args.timeout <= 900):
        parser.error("Provide a Teams message ID, numeric version, SHA-256 image digest, and timeout in 1..900 seconds.")
    if not (args.reply_contains or args.trace_evidence) or any(
        not plain(text) or len(text) > 400 for text in args.reply_contains + args.trace_evidence
    ):
        parser.error("Provide at least one bounded, nonempty reply or trace outcome witness.")
    if any(re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", name) is None
           for name in args.require_tool + args.require_bound_tool + args.exactly_once):
        parser.error("Provide valid SDK tool identifiers.")
    if not args.execute:
        print("Plan: check the pinned release and read the existing owner conversation, Hub and SDK trace. No writes.")
        return 0
    try:
        if not args.env.is_file():
            raise ValueError("The local deployment .env does not exist.")
        env = load_env_dict(args.env)
        os.environ.update(env)
        os.environ["PP_AUTH_ALLOW_INTERACTIVE"] = "false"
        from run_first_stage import skill_root

        root = skill_root(args.env.resolve().parent)
        sys.path.insert(0, str(root / "scripts"))
        sys.path.insert(0, str(root.parent / "standard" / "scripts"))
        import auth_helper
        from check_teams_e2e_consent import inspect

        if not env.get("TEAMS_E2E_GRAPH_CLIENT_ID"):
            raise KeyError("TEAMS_E2E_GRAPH_CLIENT_ID")
        with auth_helper.get_session(GRAPH_SCOPE) as graph:
            consent = inspect(graph, client_id=env["TEAMS_E2E_GRAPH_CLIENT_ID"], owner_id=env["AGENT_OWNER_ID"])
        if not (consent["ready"] and consent["ownerBound"] and not consent["tenantWideGrant"]
                and not consent["adminConsentRequiredByScope"]):
            print("UNMEASURED: the Teams test client needs owner-only delegated consent.", file=sys.stderr)
            return 2
        verify_release(env, args.runtime_version, args.image_digest)
        acc = Acceptance(env, auth_helper, timeout=args.timeout)
        acc.runtime_version = args.runtime_version
        acc.connect(require_skills=False, existing_only=True)
        print(json.dumps(verify_turn(acc, args)))
        return 0
    except RequestException as error:
        status = error.response.status_code if error.response is not None else "connection failure"
        print(f"UNMEASURED: read-only verification failed ({status}). No action was replayed.", file=sys.stderr)
        return 2
    except (TimeoutError, KeyError) as error:
        detail = str(error) if isinstance(error, TimeoutError) else "a required setting or response field is missing"
        print(f"UNMEASURED: {detail}. No action was replayed.", file=sys.stderr)
        return 2
    except ClientAuthenticationError:
        print("UNMEASURED: cached authentication is unavailable. Use the approved sign-in before retrying the read.", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"UNMEASURED: {type(error).__name__} while reading verification evidence.", file=sys.stderr)
        return 2
    except (ValueError, RuntimeError) as error:
        print(f"NOT VERIFIED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
