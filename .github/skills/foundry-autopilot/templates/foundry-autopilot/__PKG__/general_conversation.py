"""Caller-scoped multi-turn general conversation with safe public web search and preface guards."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

from .outbound_formatting import normalize_teams_markdown

logger = logging.getLogger(__name__)

MAX_TURNS = 16  # 8 user/assistant pairs
MAX_TURN_CHARS = 2_000

_PRIVATE_IDENTIFIER = re.compile(
    r"(?:\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b|https?://\S+\.(?:sharepoint\.com|dynamics\.com|microsoft\.com/l/))",
    re.I,
)
_WEATHER_QUERY = re.compile(r"天気|気温|降水|雨降|傘いる|予報|weather|forecast", re.I)
# Common location indicators (prefecture/city/ward/station suffixes or major Japanese/English place tokens).
_LOCATION_HINT = re.compile(
    r"(?:都|道|府|県|市|区|町|村|駅|周辺|地方|エリア"
    r"|東京|横浜|川崎|名古屋|大阪|京都|神戸|札幌|仙台|さいたま|千葉|広島|福岡|那覇|沖縄|北海道"
    r"|品川|新宿|渋谷|池袋|東京駅|丸の内|大手町|六本木|銀座|秋葉原|上野|大崎|五反田|目黒|恵比寿|新橋|浜松町|田町|横浜駅|梅田|難波|博多|栄"
    r"|\b(?:in|at|for)\s+[A-Z][a-z]{2,})",
)
_PURE_GREETING_OR_OK = re.compile(
    r"^\s*(?:おはよう(?:ございます)?|こんにちは|こんばんは|お疲れ(?:さま|様)(?:です)?|"
    r"ありがとう(?:ございます)?|助かる|助かりました|サンキュー|"
    r"OK|ＯＫ|いいよ|良いよ|はい|うん|了解(?:です)?|お願い(?:します)?|よろしく(?:お願いします)?)"
    r"[!！。、\s☺️😊✨👍🙏☀️🌙]*$",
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


def should_skip_acknowledgement(message: str, prev_assistant: str = "") -> bool:
    """Return True when sending a 'Checking...' preface would be redundant or misleading."""
    stripped = (message or "").strip()
    if not stripped or _PURE_GREETING_OR_OK.match(stripped):
        return True
    # Weather question without any location in the user's message:
    # the agent will immediately ask 'Which area?' rather than searching a weather site first.
    if _WEATHER_QUERY.search(stripped) and not _LOCATION_HINT.search(stripped):
        return True
    _ = prev_assistant
    return False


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
    openai_client: Any,
    model: str,
    model_provider: str,
    display_name: str,
    message: str,
    reason: str,
    zone_name: str,
    current_time: str,
    conversation_id: str = "",
    caller_id: str = "",
    home: Path | None = None,
) -> str:
    """Run a caller-isolated multi-turn general conversation with optional public web search."""
    history = load_general_history(conversation_id, caller_id, home=home)
    use_web = can_use_public_web_search(message, model_provider=model_provider, history=history)

    gen_instructions = (
        f"あなたは社内の親しみやすいAIチームメイト（{display_name}）です。"
        "相手と同じ言語で、温かく自然な口調と1〜2個の絵文字、読みやすい段落改行を使って簡潔に会話してください。\n"
        f"利用者のタイムゾーンは {zone_name}、現在時刻は {current_time} です。\n"
        "- 直前の会話の流れ（自分が直前に質問したことへの相手の返答など）を必ず踏まえて自然に会話を続けてください。"
        "自分が「どの街の天気が知りたい？」と聞いた直後に地名（「品川だよ」など）が返ってきたら、その場所の天気を答えます。\n"
        "- 天気予報、一般ニュース、公開されている技術情報・一般知識については公開Web検索を使って最新の事実を調べ、"
        "出典リンクを添えてわかりやすく答えてください（「最新の予報を直接見られない」とは言わないでください）。\n"
        "- 天気などを聞かれて場所（市区町村や駅名）がまだ分からないときは、調べたふりをせず"
        "「おはよう☺️ どこの天気が知りたい？駅名や市区町村名を教えてね！」のように短く自然に聞き返してください。\n"
        "- この会話モードでは社内の非公開データ（予定表・社内メール・Dataverse・社内ファイル）や他メンバーへの送信ツールにはアクセスできません。"
        "それらが必要な依頼のときだけ、硬いエラー用語を使わずに優しく説明し、実行したふりはしないでください。"
        "社内資料の共有を希望された場合は、リンクを貼るか「〇〇さんの『資料名』を共有してほしい」と送ってもらえれば持ち主に確認できると案内してください☺️\n"
        f"（背景メモ: {reason}）"
    )

    input_messages: list[dict[str, str]] = [
        *history,
        {"role": "user", "content": message},
    ]
    base_kwargs: dict[str, Any] = {
        "model": model,
        "instructions": gen_instructions,
        "input": input_messages,
        "max_output_tokens": 2500,
        "store": False,
    }

    response = None
    if use_web:
        try:
            response = await asyncio.wait_for(
                openai_client.responses.create(**base_kwargs, tools=[{"type": "web_search"}]),
                timeout=60,
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("Public web_search unavailable in general conversation (%s); retrying without tools", type(exc).__name__)
            response = None

    if response is None:
        response = await asyncio.wait_for(
            openai_client.responses.create(**base_kwargs),
            timeout=45,
        )

    if not response.output_text:
        try:
            response = await asyncio.wait_for(
                openai_client.responses.create(**base_kwargs, reasoning={"effort": "low"}),
                timeout=45,
            )
        except Exception:  # noqa: BLE001
            pass

    if not response.output_text:
        logger.warning("General conversation model returned no text")
        return f"今回は返信を作成できませんでした。{reason}"

    raw_answer = response.output_text.strip()
    append_general_turn(conversation_id, caller_id, message, raw_answer, home=home)
    return normalize_teams_markdown(raw_answer)
