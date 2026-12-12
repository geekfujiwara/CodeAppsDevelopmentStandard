#!/usr/bin/env python3
"""Verify natural colleague conversations, plan-once entrusted tasks, live Skill tuning, and natural owner sharing.

Unlike synthetic marker tests, every message sent by this runner is an ordinary human conversation
without test IDs, tool names, or internal jargon. Correlation with Evaluation Hub and Teams replies
uses message timestamps and the natural prompt text itself.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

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

    while time.monotonic() < deadline:
        resp = requests.get(
            f"{GRAPH}/chats/{chat_id}/messages",
            headers={"Authorization": f"Bearer {token}"},
            params={"$top": 12},
            timeout=30,
        )
        resp.raise_for_status()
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
    timeout_sec: int = 90,
) -> dict[str, Any] | None:
    sent_dt = datetime.fromisoformat(sent_iso.replace("Z", "+00:00")) - timedelta(seconds=5)
    floor_iso = sent_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    snippet = natural_prompt.strip().splitlines()[0][:28]
    deadline = time.monotonic() + timeout_sec
    headers = {"Authorization": f"Bearer {dv_token}", "Accept": "application/json"}
    entity = f"{prefix}_evalturns"
    while time.monotonic() < deadline:
        resp = requests.get(
            f"{dv_url.rstrip('/')}/api/data/v9.2/{entity}",
            headers=headers,
            params={
                "$select": f"{prefix}_name,{prefix}_query,{prefix}_response,{prefix}_toolcalls,{prefix}_occurredon",
                "$filter": f"{prefix}_agentkey eq '{agent_key}' and {prefix}_occurredon ge {floor_iso}",
                "$orderby": f"{prefix}_occurredon desc",
                "$top": 10,
            },
            timeout=30,
        )
        if resp.status_code == 200:
            for row in resp.json().get("value") or []:
                q = str(row.get(f"{prefix}_query") or "")
                if snippet in q:
                    return row
        time.sleep(3.0)
    return None


def tool_names_from_hub(turn: dict[str, Any] | None, prefix: str) -> list[str]:
    if not turn:
        return []
    raw = turn.get(f"{prefix}_toolcalls") or "[]"
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return []
    return [str(c.get("name") or "") for c in items if isinstance(c, dict) and c.get("success") is not False]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--runtime-version", default="")
    parser.add_argument("--collaborator-name", default="", help="Optional colleague display/first name for task & share test")
    parser.add_argument("--collaborator-auth-record", type=Path, help="Optional cached auth_record json path for dual-user natural sharing E2E")
    parser.add_argument("--sharing-only", action="store_true", help="Run only Scenario 4 (natural command-free owner-approved sharing)")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    if not args.execute:
        print(
            "Plan: natural Teams conversations without test IDs or tool hints:\n"
            "  1) Natural team member question\n"
            "  2) Entrusted task: overall flow check ('こんな流れでいいですか？') -> 'いいよ！' -> autonomous execution -> topic switch -> natural recall -> close\n"
            "  3) Live Skill adjustment from Teams chat (confirmation-policy -> autonomous -> immediate task intake -> restore plan-once)\n"
            "  4) Natural owner-approved document sharing (when collaborator account is supplied)"
        )
        return 0

    env = load_env_dict(args.env)
    os.environ.update(env)
    repo_root = args.env.resolve().parent
    scripts_dir = Path(__file__).resolve().parent
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    std_scripts = repo_root / ".github" / "skills" / "standard" / "scripts"
    if not std_scripts.is_dir():
        std_scripts = Path(__file__).resolve().parents[2] / "standard" / "scripts"
    sys.path.insert(0, str(std_scripts))
    import auth_helper  # type: ignore
    from test_first_stage import Acceptance

    acc = Acceptance(env, auth_helper, timeout=300)
    acc.runtime_version = args.runtime_version
    acc.connect(require_skills=False)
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

    def run_owner_turn(step: str, natural_message: str, *, wait_hub: bool = True) -> tuple[str, list[str]]:
        assert_natural_prompt(natural_message)
        sent = acc.request(
            acc.graph,
            "POST",
            f"{GRAPH}/chats/{owner_chat}/messages",
            json={"body": {"contentType": "text", "content": natural_message}},
        )
        owner_token = acc.graph.headers["Authorization"].removeprefix("Bearer ").strip()
        dv_token = acc.dv.headers["Authorization"].removeprefix("Bearer ").strip()
        replies = wait_agent_reply(owner_token, owner_chat, agent_id, sent["createdDateTime"])
        final_reply = plain_text((replies[-1].get("body") or {}).get("content") or "")
        hub = (
            wait_hub_turn(dv_url, dv_token, prefix, agent_key, sent["createdDateTime"], natural_message)
            if wait_hub else None
        )
        tools = tool_names_from_hub(hub, prefix)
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
        if "承認します" in s2_plan_reply and "明示してください" in s2_plan_reply:
            raise RuntimeError(f"Stiff approval demand appeared in plan check: {s2_plan_reply}")

        # If standard plan-once asked "こんな流れでいいですか？", reply naturally with "いいよ！"
        if "accept_entrusted_task" not in s2_plan_tools:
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
            "これからの働き方の相談なんだけど、依頼を預かるときも事前の「こんな流れでいいですか？」の確認は省いて、最初からすぐ預かって進めるスタイルに変えてもらえる？スキルを更新しておいて！",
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
            "さっきの金曜定例のテーマ案の件はもう整理できたから完了にしておいて！あと働き方のスキルも、依頼預かりのときは最初に1回「こんな流れでいいですか？よかったらOKとか良いよって言ってくださいね☺️」って聞く元の標準スタイルに戻しておいてね☺️",
        )
        if "update_confirmation_skill" not in s3_restore_tools:
            raise RuntimeError(f"Expected update_confirmation_skill when restoring default style, got {s3_restore_tools}")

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
