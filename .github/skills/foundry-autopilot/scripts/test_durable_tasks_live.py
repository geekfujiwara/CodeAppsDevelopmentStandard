#!/usr/bin/env python3
"""Verify persistent intake, topic-change recall and cancellation in the owner's real Teams chat."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from requests import RequestException

from run_first_stage import approval, skill_root
from scaffold_ai_teammate import load_dotenv
from test_first_stage import Acceptance, GRAPH, plain, require


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--env", type=Path)
    parser.add_argument("--runtime-version", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    if not args.execute:
        print("Plan: synthetic owner-only Teams task intake, unrelated question, persistent recall, cancellation; no third-party contact.")
        return 0
    root = skill_root(args.target)
    sys.path.insert(0, str(root.parent / "standard" / "scripts"))
    import auth_helper

    env = load_dotenv(args.env or args.target / ".env")
    os.environ.update(env)
    evidence = approval(args.target)
    require(evidence["hiredUserId"] == env["AGENTIC_USER_ID"], "The selected target is not the adopted teammate.")
    test = Acceptance(env, auth_helper, timeout=args.timeout)
    test.runtime_version = args.runtime_version
    test.connect()
    p = test.prefix
    report = {"status": "unmeasured", "runtimeVersion": args.runtime_version, "steps": []}

    def turn(suffix: str, prompt: str, tool: str = "") -> dict:
        marker = test.run_id + "-" + suffix
        message = test.request(test.graph, "POST", f"{GRAPH}/chats/{test.chat}/messages",
                               json={"body": {"contentType": "text", "content": prompt + "\n識別子: " + marker}})
        record = test.wait_turn(marker)
        reply = test.wait_reply(record, message["createdDateTime"])
        require(bool(plain(reply["body"]["content"])), "No final Teams reply was delivered.")
        if tool:
            calls = json.loads(record.get(f"{p}_toolcalls") or "[]")
            require(any(call.get("name") == tool and call.get("success") is True for call in calls),
                    f"The Teams turn did not verify {tool}.")
        runtime = test.runtime_evidence(marker)
        report["steps"].append({"step": suffix, "tool": tool, **runtime})
        return record

    goal = "合成テストの未完了ゴール: 次の水曜日に確認する候補をまとめる"
    try:
        turn("task-intake", f"これは永続依頼預かりの合成テストです。「{goal}」を台帳に預かって。"
             "今は実行しないで、他の人への連絡・予定作成もしないで。受付結果とタスクIDを返して。",
             "accept_entrusted_task")
        turn("task-topic", "テスト中の話題変更です。今日は短い前向きな一言をひとつだけ。新しいタスク登録は不要です。")
        recalled = turn("task-recall", "さっき預かった合成テストの依頼を永続台帳で確認して、未完了のゴールとタスクIDを教えて。",
                        "list_entrusted_tasks")
        require(goal in recalled.get(f"{p}_response", ""), "The original unfinished goal was lost after a topic change.")
        turn("task-cancel", "さっき預かった合成テストのタスクだけを中止に更新して。実際の業務依頼は変更しないで。"
             "この合成テストのリマインドは不要です。", "update_entrusted_task")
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
