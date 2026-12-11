#!/usr/bin/env python3
"""Collect a hosted-agent trace and correlated Application Insights telemetry."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT_ROOT = Path(__file__).resolve().parent
if not (SCRIPT_ROOT / "autopilot_monitoring.py").is_file():
    from run_first_stage import skill_root

    SCRIPT_ROOT = skill_root(SCRIPT_ROOT.parent) / "scripts"
    sys.path.insert(0, str(SCRIPT_ROOT))
sys.path.insert(0, str(SCRIPT_ROOT.parents[1] / "standard" / "scripts"))

from autopilot_monitoring import ARM, LOGS, Destination, project_resource_id, select_connection
from scaffold_ai_teammate import load_dotenv

TABLES = ("AppRequests", "AppDependencies", "AppTraces", "AppExceptions")
MAX_ROWS = 1000


def parse_time(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Times must be ISO 8601 with a timezone.") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Times must include a timezone.")
    return result.astimezone(timezone.utc)


def build_queries(component: str, trace_id: str, start: datetime, end: datetime) -> dict[str, str]:
    if not re.fullmatch(r"[a-fA-F0-9]{32}", trace_id) or int(trace_id, 16) == 0:
        raise ValueError("Trace ID must be a nonzero 32-digit hexadecimal ID.")
    if start.tzinfo is None or end.tzinfo is None or not start < end <= start + timedelta(days=7):
        raise ValueError("Provide a timezone-aware interval of at most seven days.")
    begin = start.astimezone(timezone.utc).isoformat()
    finish = end.astimezone(timezone.utc).isoformat()
    return {
        table: (
            f"{table} | where _ResourceId =~ {json.dumps(component)} "
            f"and TimeGenerated >= datetime({begin}) and TimeGenerated < datetime({finish}) "
            f"and OperationId =~ {json.dumps(trace_id.lower())} "
            f"| order by TimeGenerated asc | take {MAX_ROWS + 1}"
        )
        for table in TABLES
    }


def collect(logs, destination: Destination, queries: dict[str, str]) -> dict[str, list[dict]]:
    result = {}
    for table, query in queries.items():
        response = logs.get(
            f"{LOGS}/v1/workspaces/{destination.workspace_guid}/query",
            params={"query": query}, timeout=60,
        )
        response.raise_for_status()
        payload = response.json()
        tables = payload.get("tables", [])
        if payload.get("error") or len(tables) != 1:
            raise ValueError(f"{table}: partial or invalid query response.")
        data = tables[0]
        columns = [column["name"] for column in data["columns"]]
        rows = data["rows"]
        if len(rows) > MAX_ROWS:
            raise ValueError(f"{table}: too many rows; narrow the time interval.")
        if len(set(columns)) != len(columns) or any(len(row) != len(columns) for row in rows):
            raise ValueError(f"{table}: invalid query result shape.")
        result[table] = [dict(zip(columns, row)) for row in rows]
    if not any(result.values()):
        raise ValueError("No matching telemetry; verify the component, trace ID, time range and ingestion.")
    return result


def verify_request_attribution(result: dict[str, list[dict]], agent: str, version: str) -> None:
    if not agent.strip() or re.fullmatch(r"[1-9][0-9]*", version) is None:
        raise ValueError("Expected agent and positive numeric version are required.")
    observed: set[tuple[str, str]] = set()
    for row in result["AppRequests"]:
        properties = row.get("Properties") or {}
        if isinstance(properties, str):
            properties = json.loads(properties)
        if not isinstance(properties, dict):
            raise ValueError("Invalid request span properties.")
        name = properties.get("gen_ai.agent.name") or properties.get("azure.ai.agentserver.agent_name")
        runtime = properties.get("agent.version") or properties.get("gen_ai.agent.version")
        identifier = str(properties.get("gen_ai.agent.id") or "")
        if identifier.startswith(agent + ":"):
            name = name or agent
            runtime = runtime or identifier.removeprefix(agent + ":")
        if name and runtime:
            observed.add((str(name), str(runtime)))
    if observed != {(agent, version)}:
        raise ValueError(
            "Request spans do not unambiguously confirm the expected agent/version. "
            "Dependency content, quoted request IDs and evaluation-agent history are not attribution."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--trace-id", required=True)
    parser.add_argument("--start", required=True, help="Inclusive ISO 8601 time with timezone.")
    parser.add_argument("--end", required=True, help="Exclusive ISO 8601 time with timezone.")
    parser.add_argument("--raw-output", type=Path, help="New local file for sensitive unredacted telemetry.")
    parser.add_argument("--expected-agent", help="Require request-span attribution to this deployed agent.")
    parser.add_argument("--expected-version", help="Require the deployed version, not a quoted history version.")
    args = parser.parse_args()
    if bool(args.expected_agent) != bool(args.expected_version):
        parser.error("--expected-agent and --expected-version must be supplied together.")
    env = load_dotenv(args.env)
    for key, value in env.items():
        os.environ.setdefault(key, value)
    env.update(os.environ)
    start, end = parse_time(args.start), parse_time(args.end)
    # Validate user input before authentication or API calls.
    build_queries("", args.trace_id, start, end)
    import auth_helper

    with auth_helper.get_session(f"{ARM}/.default") as arm:
        connection = select_connection(arm, project_resource_id(env))
        if connection is None:
            raise ValueError("The project has no Application Insights connection.")
        destination, _ = Destination.from_component(arm, connection["properties"]["target"])
    queries = build_queries(destination.component_id, args.trace_id, start, end)
    with auth_helper.get_session(f"{LOGS}/.default") as logs:
        result = collect(logs, destination, queries)
    if args.raw_output:
        with args.raw_output.open("x", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
        print("Unredacted telemetry saved locally; do not publish or share without authorization.")
    for table in TABLES:
        print(f"{table}: {len(result[table])}")
    if args.expected_agent:
        verify_request_attribution(result, args.expected_agent, args.expected_version)
        print("Request spans confirm the expected agent and version; business outcome is still unverified.")
    if not result["AppRequests"]:
        print("Warning: no request span found; agent/version attribution is unverified.", file=sys.stderr)
    print("Counts do not establish root cause, user-visible delivery, or complete telemetry.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, OSError) as exc:
        print(f"Trace collection failed: {exc}", file=sys.stderr)
        sys.exit(2)
