"""Caller-scoped multi-turn general conversation with safe public web search and preface guards."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Awaitable, Callable

from .outbound_formatting import normalize_teams_markdown

logger = logging.getLogger(__name__)

MAX_TURNS = 16  # 8 user/assistant pairs
MAX_TURN_CHARS = 2_000

_PRIVATE_IDENTIFIER = re.compile(
    r"(?:\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b|https?://\S+\.(?:sharepoint\.com|dynamics\.com|microsoft\.com/l/))",
    re.I,
)
def _history_path(conversation_id: str, caller_id: str, home: Path | None = None) -> Path | None:
    conv = (conversation_id or "").strip()
    caller = (caller_id or "").strip().casefold()
    if not conv or not caller:
        return None
    digest = hashlib.sha256(f"{conv}|{caller}".encode("utf-8")).hexdigest()[:24]
    base = home or Path.home()
    return base / "general-conversations" / f"{digest}.json"


def load_general_history(
    conversation_id: str,
    caller_id: str,
    *,
    home: Path | None = None,
) -> list[dict[str, str]]:
    path = _history_path(conversation_id, caller_id, home)
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in messages[-MAX_TURNS:]:
        if (
            isinstance(item, dict)
            and item.get("role") in {"user", "assistant"}
            and isinstance(item.get("content"), str)
            and item["content"].strip()
        ):
            cleaned.append({
                "role": item["role"],
                "content": item["content"].strip()[:MAX_TURN_CHARS],
            })
    return cleaned


def append_general_turn(
    conversation_id: str,
    caller_id: str,
    user_text: str,
    assistant_text: str,
    *,
    home: Path | None = None,
) -> None:
    path = _history_path(conversation_id, caller_id, home)
    if path is None:
        return
    u_clean = (user_text or "").strip()[:MAX_TURN_CHARS]
    a_clean = (assistant_text or "").strip()[:MAX_TURN_CHARS]
    if not u_clean or not a_clean:
        return
    history = load_general_history(conversation_id, caller_id, home=home)
    history.extend([
        {"role": "user", "content": u_clean},
        {"role": "assistant", "content": a_clean},
    ])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"version": 1, "messages": history[-MAX_TURNS:]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError:
        logger.debug("Could not persist general conversation history", exc_info=True)


def latest_general_assistant_reply(
    conversation_id: str,
    caller_id: str,
    *,
    home: Path | None = None,
) -> str:
    history = load_general_history(conversation_id, caller_id, home=home)
    for item in reversed(history):
        if item["role"] == "assistant":
            return item["content"]
    # Also check same-conversation ConversationAssets text records if present (for team members)
    conv = (conversation_id or "").strip()
    if conv:
        asset_key = hashlib.sha256(conv.encode("utf-8")).hexdigest()[:24]
        asset_idx = (home or Path.home()) / "conversation-assets" / asset_key / "index.json"
        if asset_idx.is_file():
            try:
                records = json.loads(asset_idx.read_text(encoding="utf-8")).get("records") or []
                for rec in reversed(records):
                    if isinstance(rec, dict) and rec.get("kind") == "text" and rec.get("actor") == "agent":
                        txt = str(rec.get("text") or "").strip()
                        if txt:
                            return txt[:400]
            except (OSError, json.JSONDecodeError, AttributeError):
                pass
    return ""


def can_use_public_web_search(
    message: str,
    *,
    model_provider: str,
    history: list[dict[str, str]] | None = None,
) -> bool:
    if (model_provider or "").strip().lower() != "azure":
        return False
    if _PRIVATE_IDENTIFIER.search(message or ""):
        return False
    for turn in history or []:
        if turn.get("role") == "user" and _PRIVATE_IDENTIFIER.search(turn.get("content") or ""):
            return False
    return True


async def run_general_conversation(
    *,
    ask: Callable[[str, str, list[dict[str, str]], bool], Awaitable[str]],
    model_provider: str,
    display_name: str,
    message: str,
    reason: str,
    zone_name: str,
    current_time: str,
    public_web_available: bool = True,
    scoped_workflows_available: bool = False,
    conversation_id: str = "",
    caller_id: str = "",
    home: Path | None = None,
) -> str:
    """Run a caller-isolated multi-turn general conversation with optional public web search."""
    history = load_general_history(conversation_id, caller_id, home=home)
    use_web = public_web_available and can_use_public_web_search(
        message, model_provider=model_provider, history=history,
    )

    gen_instructions = (
        f"あなたは社内の親しみやすいAIチームメイト（{display_name}）です。"
        "相手と同じ言語で、温かく自然な口調と1〜2個の絵文字、読みやすい段落改行を使って簡潔に会話してください。\n"
        f"利用者のタイムゾーンは {zone_name}、現在時刻は {current_time} です。\n"
        "- 直前の会話の流れ（自分が直前に質問したことへの相手の返答など）を必ず踏まえて自然に会話を続けてください。"
        "自分が「どの街の天気が知りたい？」と聞いた直後に地名（「品川だよ」など）が返ってきたら、その場所の天気を答えます。\n"
        + ("- 天気予報や一般ニュースなどの最新情報は公開Web検索を使い、出典リンクを添えてください。"
           "検索に失敗した場合は、調べたふりをせずに伝えてください。\n" if use_web else
           "- このターンは公開Web検索を利用できません。最新情報を調べたふりをしないでください。\n")
        + "- 天気などを聞かれて場所（市区町村や駅名）がまだ分からないときは、調べたふりをせず"
        "「おはよう☺️ どこの天気が知りたい？駅名や市区町村名を教えてね！」のように短く自然に聞き返してください。\n"
        "- この会話モードでは社内の非公開データ（予定表・社内メール・Dataverse・社内ファイル）へ一般アクセスできません。"
        + ("本人と宛先を照合する専用ツールがあれば、その用途の範囲に限って利用できます。\n"
           if scoped_workflows_available else "他メンバーへの送信ツールも利用できません。\n")
        + "必要な操作を実行できない場合だけ、硬いエラー用語を使わず説明し、実行したふりはしないでください。"
        "社内資料の共有を希望された場合は、リンクを貼るか「〇〇さんの『資料名』を共有してほしい」と送ってもらえれば持ち主に確認できると案内してください☺️\n"
        f"（背景メモ: {reason}）"
    )

    response = await ask(gen_instructions, message, history, use_web)
    if not response.strip():
        logger.warning("General conversation model returned no text")
        return f"今回は返信を作成できませんでした。{reason}"

    raw_answer = response.strip()
    append_general_turn(conversation_id, caller_id, message, raw_answer, home=home)
    return normalize_teams_markdown(raw_answer)
