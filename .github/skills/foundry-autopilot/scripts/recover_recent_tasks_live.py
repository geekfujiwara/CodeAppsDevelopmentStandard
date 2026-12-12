#!/usr/bin/env python3
"""Ask the adopted teammate to restore recent original requests using its own identity."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from run_first_stage import approval, skill_root
from scaffold_ai_teammate import load_dotenv
from test_first_stage import Acceptance, GRAPH, plain, require


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--env", type=Path)
    parser.add_argument("--runtime-version", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not args.execute:
        print("Plan: owner-authorized recovery of original unfinished requests from the last 24 hours; one acknowledgement per source.")
        return 0
    root = skill_root(args.target)
    sys.path.insert(0, str(root.parent / "standard" / "scripts"))
    import auth_helper

    env = load_dotenv(args.env or args.target / ".env")
    os.environ.update(env)
    require(approval(args.target)["hiredUserId"] == env["AGENTIC_USER_ID"], "Adopted target mismatch.")
    test = Acceptance(env, auth_helper, timeout=600)
    test.runtime_version = args.runtime_version
    test.connect()
    marker = test.run_id + "-task-recovery"
    prompt = (
        "過去24時間の依頼を、元のTeams会話の後続履歴まで確認して永続台帳へ復元・登録してください。"
        "あなた自身のWork IQの読取権限で、会話と依頼者を確認してください。"
        "未完了の具体的なゴールだけを restore_recent_entrusted_task で登録し、元の依頼者へ一度だけ受付を返してください。"
        "完了・中止・テスト・重複は除外し、承認の短い返事だけを独立タスクにしないでください。"
        "今回の復元依頼自体も遡及登録の対象外です。"
        "以前の通信・ページ検証エラーだけを理由に未登録の依頼を除外せず、今回の復元ツールで原sourceを再検証してください。"
        "既存の受付や送信結果不明の通知は再送せず、登録済みのタスクは重複させないでください。"
        "Work IQのポリシー拒否があれば別経路で読み直さず、その対象だけ未確認として独立作業を続けてください。"
        "記録と受付以外に、元の依頼の新規送信・予定作成・共有はまだ行わないでください。"
        "最後に、確認した会話数、登録したタスク数、元の依頼者への受付送信数、未確認を区別して返してください。"
        "\n識別子: " + marker
    )
    sent = test.request(test.graph, "POST", f"{GRAPH}/chats/{test.chat}/messages",
                        json={"body": {"contentType": "text", "content": prompt}})
    turn = test.wait_turn(marker)
    reply = test.wait_reply(turn, sent["createdDateTime"])
    runtime = test.runtime_evidence(marker)
    calls = json.loads(turn.get(f"{test.prefix}_toolcalls") or "[]")
    restored = [call for call in calls if call.get("name") == "restore_recent_entrusted_task"]
    report = {
        **runtime, "restoreCalls": len(restored),
        "successfulRestoreCalls": sum(call.get("success") is True for call in restored),
        "reply": plain(reply["body"]["content"]),
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if restored and all(call.get("success") is True for call in restored) else 2


if __name__ == "__main__":
    raise SystemExit(main())
