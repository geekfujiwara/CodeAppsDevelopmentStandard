#!/usr/bin/env python3
"""Use agent-identity Foundry Routines for existing schedule state, without Logic Apps."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from provision_schedule_trigger import (
    ARM_SCOPE, FOUNDRY_SCOPE, auth_helper, load_env, need, tick_now, workflow_path,
)

HEADERS = {"Foundry-Features": "Routines=V2Preview"}


def routine_body(agent: str, minutes: int, *, enabled: bool) -> dict:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", agent):
        raise ValueError("Invalid agent name.")
    if minutes < 5 or minutes > 60 or 60 % minutes:
        raise ValueError("The routine interval must divide 60 and be at least five minutes.")
    return {
        "enabled": enabled,
        "authorization": {"identity": "agent"},
        "triggers": {"schedule": {
            "type": "schedule", "cron_expression": f"*/{minutes} * * * *", "time_zone": "UTC",
        }},
        "action": {
            "type": "invoke_agent_invocations_api", "agent_name": agent,
            "input": {"type": "schedule_tick"},
        },
    }


def validate_workflow(workflow: dict, agent: str, endpoint: str) -> None:
    definition = workflow.get("properties", {}).get("definition", {})
    if isinstance(definition, str):
        definition = json.loads(definition)
    actions = definition.get("actions", {})
    triggers = definition.get("triggers", {})
    action = actions.get("Run_due_schedules", {})
    inputs = action.get("inputs", {})
    target = urlsplit(inputs.get("uri", ""))
    expected = urlsplit(f"{endpoint}/agents/{agent}/endpoint/protocols/invocations")
    if (set(actions) != {"Run_due_schedules"} or action.get("type") != "Http"
            or inputs.get("body") != {"type": "schedule_tick"}
            or inputs.get("method") != "POST"
            or (target.scheme, target.netloc, target.path) != (expected.scheme, expected.netloc, expected.path)
            or len(triggers) != 1
            or next(iter(triggers.values())).get("type") != "Recurrence"):
        raise ValueError("The specified workflow is not the expected single-agent schedule tick; nothing deleted.")


def call(session, method: str, url: str, body: dict | None = None, *, missing: bool = False):
    response = session.request(method, url, json=body, headers=HEADERS, timeout=90)
    if missing and response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json() if response.content else {}


def verify_routine(saved: dict, body: dict) -> None:
    if any(saved.get(key) != body[key] for key in ("enabled", "triggers", "action")):
        raise ValueError("Foundry routine read-back differs from the intended trigger.")
    if (saved.get("authorization") or {}).get("identity") != "agent":
        raise ValueError("The routine must execute using the agent identity, not its creator.")


def remove_unused_meeting_workflow(ai, arm, endpoint: str, agent: str) -> None:
    agent_data = call(ai, "GET", f"{endpoint}/agents/{agent}?api-version=v1")
    if "invocations" not in (agent_data.get("agent_endpoint") or {}).get("protocols", []):
        raise ValueError("The agent's native routine endpoint is not available.")
    url = f"https://management.azure.com{workflow_path(agent + '-meeting-deadline')}"
    workflow = call(arm, "GET", url, missing=True)
    if workflow is None:
        print("OK legacy meeting Logic App absent.")
        return
    definition = workflow.get("properties", {}).get("definition", {})
    actions = definition.get("actions", {})
    dispatch = actions.get("Dispatch_one_meeting", {}).get("inputs", {})
    target = urlsplit(dispatch.get("uri", ""))
    expected = urlsplit(f"{endpoint}/agents/{agent}/endpoint/protocols/invocations")
    dynamic_target = (
        f"@concat('{endpoint}/agents/{agent}/endpoint/protocols/invocations"
        "?api-version=v1&agent_session_id=meeting-wake-', workflow().run.name)"
    )
    if (set(actions) != {"Wait_until_due", "Dispatch_one_meeting"}
            or set(definition.get("triggers", {})) != {"On_approved_meeting"}
            or (dispatch.get("body") or {}).get("type") != "meeting_wake"
            or ((target.scheme, target.netloc, target.path) != (expected.scheme, expected.netloc, expected.path)
                and dispatch.get("uri") != dynamic_target)):
        raise ValueError("The meeting workflow does not match the obsolete single-agent contract.")
    runs = call(arm, "GET", url.replace("?api-version=", "/runs?api-version="))
    if runs.get("nextLink") or any(
        item.get("properties", {}).get("status") not in {"Succeeded", "Failed", "Cancelled", "Skipped", "TimedOut", "Aborted"}
        for item in runs.get("value", [])
    ):
        raise ValueError("Meeting workflow has incomplete/pending history; migrate each pending timer first.")
    call(arm, "DELETE", url)
    if call(arm, "GET", url, missing=True) is not None:
        raise ValueError("The obsolete meeting workflow is still present.")
    print("OK unused legacy meeting Logic App removed; no pending timer data.")


def wait_run(session, url: str, *, start: int, timeout: int, manual: bool, dispatch_id: str = "") -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        history = call(session, "GET", url.replace("?api-version=v1", "/runs?api-version=v1"))
        for run in history.get("data", []):
            stamp = run.get("created_at") or run.get("scheduled_fire_at") or run.get("started_at") or 0
            if isinstance(stamp, str):
                stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            if dispatch_id and run.get("dispatch_id") != dispatch_id:
                continue
            if not isinstance(stamp, (int, float)) or stamp < start:
                continue
            if not manual and run.get("trigger_type") != "schedule":
                continue
            if run.get("phase") == "completed" and run.get("error_status_code") is None:
                return run
            if run.get("phase") in {"failed", "cancelled"}:
                raise ValueError(f"Routine dispatch failed: {run.get('error_status_code')}; Logic App retained.")
        time.sleep(10)
    raise TimeoutError("No completed routine run in the verification window; Logic App retained.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path)
    parser.add_argument("--agent-name")
    parser.add_argument("--logic-app-name", help="Exact existing schedule workflow to migrate.")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--tick-now", action="store_true")
    parser.add_argument("--delete-logic-app", action="store_true")
    parser.add_argument("--remove-unused-meeting-workflow", action="store_true")
    parser.add_argument("--wait-seconds", type=int, default=1200)
    args = parser.parse_args()
    load_env(args.env)
    agent = args.agent_name or need("AGENT_NAME")
    if args.tick_now:
        tick_now(agent)
        return 0
    minutes = int(os.getenv("SCHEDULE_TICK_MINUTES") or 15)
    body = routine_body(agent, minutes, enabled=True)
    endpoint = need("FOUNDRY_PROJECT_ENDPOINT").rstrip("/")
    name = f"{agent}-schedule"
    url = f"{endpoint}/routines/{name}?api-version=v1"
    legacy = args.logic_app_name or os.getenv("SCHEDULE_LOGIC_APP_NAME") or name
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", legacy):
        raise ValueError("Invalid Logic App name.")
    if not args.execute:
        print(json.dumps({"routine": name, "definition": body, "legacy": legacy,
                          "delete_after_verification": args.delete_logic_app}, indent=2))
        return 0
    with auth_helper.get_session(FOUNDRY_SCOPE) as ai, auth_helper.get_session(ARM_SCOPE) as arm:
        if args.remove_unused_meeting_workflow:
            remove_unused_meeting_workflow(ai, arm, endpoint, agent)
            return 0
        legacy_url = f"https://management.azure.com{workflow_path(legacy)}"
        workflow = call(arm, "GET", legacy_url, missing=True)
        if workflow:
            validate_workflow(workflow, agent, endpoint)
            if not args.delete_logic_app:
                raise ValueError("Existing Logic App detected; explicitly migrate with --delete-logic-app.")
        existing = call(ai, "GET", url, missing=True)
        if existing:
            verify_routine(existing, {**body, "enabled": existing.get("enabled")})
            if existing.get("enabled"):
                if workflow:
                    raise ValueError("Both triggers already exist; inspect execution history before proceeding.")
                print("OK agent-identity schedule routine already matches; no Logic App exists.")
                return 0
        disabled = {**body, "enabled": False}
        call(ai, "PUT", url, disabled)
        verify_routine(call(ai, "GET", url), disabled)
        # Inspect the canonical store without claiming or replaying due work.
        started = int(time.time())
        payload = {"type": "invoke_agent_invocations_api", "input": {
            "type": "schedule_op", "op": "list", "args": {"owner_id": str(uuid.uuid4())},
        }}
        if "evaluation" in agent:
            # Evaluation agent supports ticks only; its own worker claims queued rows.
            payload["input"] = {"type": "schedule_tick"}
        dispatch = call(ai, "POST", url.replace("?api-version=v1", ":dispatch_async?api-version=v1"), {"payload": payload})
        if not dispatch.get("dispatch_id"):
            raise ValueError("Manual dispatch did not return a correlation ID.")
        wait_run(ai, url, start=started, timeout=180, manual=True, dispatch_id=dispatch["dispatch_id"])
        if workflow:
            response = arm.post(legacy_url.replace("?api-version=", "/disable?api-version="), timeout=90)
            response.raise_for_status()
        try:
            started = int(time.time())
            call(ai, "PUT", url, body)
            verify_routine(call(ai, "GET", url), body)
            run = wait_run(ai, url, start=started, timeout=args.wait_seconds, manual=False)
        except (ValueError, TimeoutError, OSError):
            call(ai, "PUT", url, disabled)
            if workflow:
                response = arm.post(legacy_url.replace("?api-version=", "/enable?api-version="), timeout=90)
                response.raise_for_status()
            raise
        if workflow:
            call(arm, "DELETE", legacy_url)
            if call(arm, "GET", legacy_url, missing=True) is not None:
                raise ValueError("The replaced Logic App is still present.")
        print(f"OK {name}: scheduled run {run.get('phase')}; original agent/store preserved; replaced Logic App absent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
