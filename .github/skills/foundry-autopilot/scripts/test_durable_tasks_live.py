#!/usr/bin/env python3
"""Verify natural plan-once task intake, topic-change recall, and completion in the owner's real Teams chat.

All messages sent are natural everyday colleague conversations without synthetic test markers or tool hints.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from requests import RequestException

from run_first_stage import approval, skill_root
from test_first_stage import Acceptance, GRAPH, plain, require
from test_natural_teammate_e2e import (
    assert_natural_prompt,
    plain_text,
    tool_names_from_hub,
    verify_harness_runtime,
    assert_plan_once,
    wait_agent_reply,
    wait_hub_turn,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--env", type=Path)
    parser.add_argument("--runtime-version", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    if not args.execute:
        print("Plan: natural Teams task intake ('こんな流れでいいですか？' -> 'いいよ！'), unrelated small talk, natural recall, and completion without test IDs.")
        return 0
    root = skill_root(args.target)
    sys.path.insert(0, str(root / "scripts"))
    sys.path.insert(0, str(root.parent / "standard" / "scripts"))
    import auth_helper
    from scaffold_ai_teammate import load_dotenv

    env = load_dotenv(args.env or args.target / ".env")
    os.environ.update(env)
    evidence = approval(args.target)
    require(evidence["hiredUserId"] == env["AGENTIC_USER_ID"], "The selected target is not the adopted teammate.")
    test = Acceptance(env, auth_helper, timeout=args.timeout)
    test.runtime_version = args.runtime_version
    test.connect(require_skills=False)
    p = test.prefix
    dv_url = env["DATAVERSE_URL"]
    report = {"status": "unmeasured", "runtimeVersion": args.runtime_version, "steps": []}

    def natural_turn(step: str, prompt: str, *, require_tool: str = "") -> tuple[str, list[str], dict]:
        assert_natural_prompt(prompt)
        message = test.request(
            test.graph, "POST", f"{GRAPH}/chats/{test.chat}/messages",
            json={"body": {"contentType": "text", "content": prompt}},
        )
        owner_token = test.graph.headers["Authorization"].removeprefix("Bearer ").strip()
        dv_token = test.dv.headers["Authorization"].removeprefix("Bearer ").strip()
        replies = wait_agent_reply(owner_token, test.chat, test.agent, message["createdDateTime"])
        reply_text = plain_text((replies[-1].get("body") or {}).get("content") or "")
        require(bool(plain(reply_text)), "No final Teams reply was delivered.")
        record = wait_hub_turn(dv_url, dv_token, p, test.key, message["createdDateTime"], prompt, conversation_id=test.chat)
        require(record is not None, f"Hub turn was not recorded for step {step}.")
        verify_harness_runtime(test, record)
        tools = tool_names_from_hub(record, p)
        if require_tool:
            require(require_tool in tools, f"The Teams turn did not verify {require_tool}; got {tools}.")
        report["steps"].append({"step": step, "tools": tools, "replyPreview": reply_text[:200]})
        return reply_text, tools, record

    goal_keyword = "水曜の定例アジェンダ"
    try:
        plan_reply, plan_tools, _ = natural_turn(
            "task-plan",
            "来週の水曜の定例アジェンダ候補を整理して進めていきたいんだけど、忘れないように預かって進めてもらえる？",
        )
        assert_plan_once(plan_reply, plan_tools)
        natural_turn("task-casual-ok", "いいよ！その流れでお願い☺️", require_tool="accept_entrusted_task")
        natural_turn("task-topic", "あ、ちょっと雑談なんだけど、雨の日に気分が上がる飲み物って何がおすすめ？")
        recalled_reply, _, _ = natural_turn(
            "task-recall",
            "ところで、さっき預かってもらった水曜の定例アジェンダの件って今どうなってるっけ？",
            require_tool="list_entrusted_tasks",
        )
        require("水曜" in recalled_reply or "アジェンダ" in recalled_reply, "The original unfinished goal was lost after a topic change.")
        natural_turn(
            "task-complete",
            "ありがとう！水曜の定例アジェンダの件、さっきチームで決まったからもう完了にしておいて大丈夫だよ👍",
            require_tool="update_entrusted_task",
        )
        report["status"] = "passed"
        print(json.dumps(report, ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, TimeoutError, RequestException) as error:
        report.update(status="failed", error=str(error))
        print(json.dumps(report, ensure_ascii=False))
        return 2
    finally:
        output = args.target / "regression" / "durable-task-live-results.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
