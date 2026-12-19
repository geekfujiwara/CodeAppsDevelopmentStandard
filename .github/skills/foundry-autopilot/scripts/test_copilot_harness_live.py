#!/usr/bin/env python3
"""Verify the shared SDK adapter with synthetic data and a real BYOK model."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import sys
import uuid
from pathlib import Path

from copilot import define_tool
from pydantic import BaseModel
from opentelemetry import context, trace

from check_copilot_harness import require_project


class Product(BaseModel):
    a: int
    b: int


async def verify_schedule_cancellation(package, brain, bearer: str) -> None:
    schedules = importlib.import_module(f"{package.name}.schedules")
    semantic = importlib.import_module(f"{package.name}.semantic_intent")
    book = schedules.ScheduleBook(schedules.MemoryRows())
    reference = {"conversation": {"id": "synthetic-schedule-chat"}}
    owner = str(uuid.uuid4())
    titles = ("週次レポート", "朝のニュース", "進捗共有案", "資料の棚卸し")
    for title in titles:
        await book.create(
            owner_id=owner, owner_name="Requester", title=title, instruction="Synthetic schedule",
            repeat="daily", at="10:00", zone_name="Asia/Tokyo", reference=reference,
        )
    tools = schedules.build_schedule_tools(
        book=book, owner_id=owner, owner_name="Requester", zone_name="Asia/Tokyo", reference=reference,
    )
    message = "定期実行は週次レポートだけ残して、ほかは取り消して。"
    with semantic.intent_scope(semantic.request_context(brain, bearer, message, [])):
        reply = await brain.ask(
            conversation_id=reference["conversation"]["id"], instructions="Help the requester in Japanese.",
            message=message, bearer_token=bearer, mcp_servers={}, tools=tools, isolated=True, channel="msteams",
        )
    remaining = await book.list_for(owner)
    if (not reply.strip() or [row["title"] for row in remaining] != [titles[0]]
            or brain.last_tool_calls[:2] != ["list_schedules", "delete_schedule"]
            or brain.last_tool_calls.count("delete_schedule") != 1
            or brain.last_tool_success[:2] != [True, True] or brain._tool_gates):
        raise RuntimeError("Schedule cancellation did not list and cancel exactly three schedules in one SDK call.")
    print("PASS real SDK: three synthetic schedules cancelled; named schedule retained.")


async def verify(root: Path, env: dict[str, str], bearer: str, schedule_cancellation: bool = False) -> None:
    package = next((root / "src").glob("*/agent_interface.py")).parent
    sys.path.insert(0, str(package.parent))
    runtime = importlib.import_module(f"{package.name}.copilot_brain")
    brain = runtime.CopilotBrain(
        project_endpoint=env["FOUNDRY_PROJECT_ENDPOINT"],
        model=env.get("AUTOPILOT_MODEL_DEPLOYMENT") or env["AZURE_OPENAI_DEPLOYMENT"],
        provider_type=env.get("COPILOT_MODEL_PROVIDER") or "azure",
        model_endpoint=env.get("COPILOT_MODEL_ENDPOINT", ""),
        turn_timeout_seconds=120,
    )
    calls: list[tuple[int, int]] = []
    trace_id = uuid.uuid4().int

    async def multiply(params: Product, _invocation) -> str:
        if trace.get_current_span().get_span_context().trace_id != trace_id:
            raise RuntimeError("The SDK tool callback lost the requesting turn's trace context.")
        calls.append((params.a, params.b))
        return str(params.a * params.b)

    tool = define_tool("calculate_product", handler=multiply, params_type=Product, skip_permission=True)
    span = trace.NonRecordingSpan(trace.SpanContext(trace_id=trace_id, span_id=1, is_remote=False))
    token = context.attach(trace.set_span_in_context(span))
    try:
        answer = await brain.ask(
            conversation_id="", instructions=(
                "Use calculate_product exactly once with the two integers in the request. "
                "Return only the numeric result. Do not do the calculation without the tool."
            ),
            message="6と7を掛けて答えてください。", bearer_token=bearer,
            mcp_servers={}, tools=[tool], isolated=True,
        )
        if (calls != [(6, 7)] or answer.strip() != "42"
                or brain.last_tool_calls != ["calculate_product"]
                or brain.last_tool_success != [True]):
            raise RuntimeError("The real SDK turn did not execute the guarded tool exactly once with the correct result.")
        if brain._tool_gates:
            raise RuntimeError("The isolated SDK invocation gate was not released.")
        print("PASS real SDK: guarded tool executed once on the same trace, correct result, isolated session removed.")
        if schedule_cancellation:
            await verify_schedule_cancellation(package, brain, bearer)
    finally:
        context.detach(token)
        await brain.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--execute", action="store_true", help="Run a real model turn (usage is billed).")
    parser.add_argument("--scenario", choices=("schedule-cancellation",),
                        help="Also verify cancellation against a synthetic schedule book.")
    args = parser.parse_args()
    root = args.env.resolve().parent
    require_project(root)
    if not args.execute:
        scenario = " and schedule cancellation" if args.scenario else ""
        print(f"Plan: synthetic multiplication{scenario} through the shared Copilot SDK; no business data or messages.")
        return 0
    from scaffold_ai_teammate import load_dotenv

    env = load_dotenv(args.env)
    os.environ.update(env)
    candidates = [Path(__file__).resolve().parents[2] / "standard" / "scripts", root / "scripts",
                  root / ".github" / "skills" / "standard" / "scripts"]
    auth_dir = next(path for path in candidates if (path / "auth_helper.py").is_file())
    sys.path.insert(0, str(auth_dir))
    auth = importlib.import_module("auth_helper")
    asyncio.run(verify(
        root, env, auth.get_token("https://ai.azure.com/.default"),
        schedule_cancellation=args.scenario == "schedule-cancellation",
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
