"""Skill-driven confirmation and autonomy policy editable from Teams chat without code changes."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from azure.core.exceptions import AzureError
from copilot import Tool, define_tool
from copilot.tools import ToolResult
import httpx
from pydantic import BaseModel, Field

from .skill_sync import FRONT_MATTER, parse_front_matter

if TYPE_CHECKING:
    from .custom_skills import CustomSkillStore

logger = logging.getLogger(__name__)

POLICY_SKILL_NAME = "confirmation-policy"
POLICY_OVERRIDE_NAME = "confirmation-policy-override"
UPDATE_POLICY_TOOL = "update_confirmation_skill"
AutonomyMode = Literal["autonomous", "plan-once", "careful"]

DEFAULT_SHARE_PHRASE = "共有してもいいですか？よかったらOKとか良いよって言ってくださいね☺️"
DEFAULT_PLAN_PHRASE = "こんな流れでいいですか？よかったらOKとか良いよって言ってくださいね☺️"
DEFAULT_TRIGGERS = [
    "確認度合い",
    "確認の頻度",
    "確認を減らして",
    "相談無しで",
    "働き方のルール",
    "確認スタイル",
]


@dataclass(frozen=True)
class ConfirmationPolicy:
    autonomy_mode: AutonomyMode = "plan-once"
    share_confirmation_phrase: str = DEFAULT_SHARE_PHRASE
    plan_confirmation_phrase: str = DEFAULT_PLAN_PHRASE
    body_markdown: str = ""
    source: str = "default"


def _local_override_path(home: Path | None = None) -> Path:
    base = home or Path.home()
    return base / ".teammate-skills" / POLICY_SKILL_NAME / "SKILL.md"


def render_confirmation_skill(
    *,
    autonomy_mode: AutonomyMode = "plan-once",
    share_confirmation_phrase: str = DEFAULT_SHARE_PHRASE,
    plan_confirmation_phrase: str = DEFAULT_PLAN_PHRASE,
    organization_preferences: str = "",
) -> str:
    clean_share = " ".join(share_confirmation_phrase.split()).strip() or DEFAULT_SHARE_PHRASE
    clean_plan = " ".join(plan_confirmation_phrase.split()).strip() or DEFAULT_PLAN_PHRASE
    prefs = organization_preferences.strip()

    if autonomy_mode == "autonomous":
        flow_rule = (
            "- **依頼預かり・段取りがある仕事（`autonomous`: 事前確認なしで即自走）**: "
            "「預かって」「進めておいて」と頼まれた仕事でも、事前の「こんな流れでいいですか？」の確認ターンは挟みません。"
            "最初のターンから `accept_entrusted_task` で台帳へ預かり、必要な社内連絡・調査まで相談なしで一気に進めて結果を報告します。"
        )
    elif autonomy_mode == "careful":
        flow_rule = (
            f"- **依頼預かり・段取りがある仕事（`careful`: 丁寧確認）**: "
            f"最初に全体の流れを示して「{clean_plan}」と確認し、他者へメッセージやメールを送る前にも送付文面を軽く見せて確認します。"
            "「いいよ」「OK」と返ってきたらそのまま実行します。"
        )
    else:
        flow_rule = (
            f"- **依頼預かり・段取りがある仕事（`plan-once`: 全体の流れだけ1回確認し、その後は相談なしで自走）**: "
            f"複数ステップの依頼預かりをお願いされたときは、最初に全体の流れだけを短く示して「{clean_plan}」と1回だけ確認します。"
            "相手が「いいよ」「OK」「お願い」のように答えたら、以降の個別ステップ（台帳登録 `accept_entrusted_task`・相手への連絡・進捗記録）は相談なしで最後まで自律的に進めます。"
        )

    extra_section = f"\n## 5. 組織で追加指定された好み・ルール\n\n{prefs}\n" if prefs else ""
    triggers_yaml = "\n".join(f"  - {json.dumps(t, ensure_ascii=False)}" for t in DEFAULT_TRIGGERS)
    return (
        "---\n"
        f"name: {POLICY_SKILL_NAME}\n"
        'description: "依頼を受けたときの確認度合い・聞き方・依頼預かりと自律実行の進め方を定める組織共通の働き方スキル"\n'
        "category: policy\n"
        f"autonomy_mode: {autonomy_mode}\n"
        f"share_confirmation_phrase: {json.dumps(clean_share, ensure_ascii=False)}\n"
        f"plan_confirmation_phrase: {json.dumps(clean_plan, ensure_ascii=False)}\n"
        f"triggers:\n{triggers_yaml}\n"
        "---\n\n"
        "# 組織の確認度合い・自律実行スタイル（confirmation-policy）\n\n"
        "同僚として一緒に気持ちよく働けるよう、確認の取りすぎや堅苦しい承認要求をやめ、次のルールで動きます。\n\n"
        "## 1. 確認なしでそのまま進めること\n\n"
        "- 社員・チーム体制の照会、予定表の空き確認、受け取った添付や資料の読み取り、Web・社内データの調査は確認なしで即実行します。\n"
        "- 会話相手の本人がすでに宛先と用件を伝えて「〇〇さんに送って」「返信して」「連絡して」「完了にして」と頼んでいる単発の依頼は、二度聞きせずにそのターンで実行します。\n\n"
        "## 2. 依頼預かり・段取りがある仕事の進め方\n\n"
        f"{flow_rule}\n\n"
        "## 3. 資料共有や確認するときの言葉遣い\n\n"
        f"- 資料の持ち主に共有確認をするときは、「{clean_share}」のように自然で柔らかい言葉で聞きます。\n"
        "- どの場面でも、「〜を承認しますと明示してください」「共有承認 `<ID>` を送ってください」のような機械的な定型文復唱やコマンド入力は求めません。\n\n"
        "## 4. チャットからの度合い調整（開発不要）\n\n"
        "- チャットで「もっと確認を減らして」「やっぱり最初に流れだけ1回聞いて」「確認するときの言い方を〜にして」と伝えられたら、確認を取り直さず `update_confirmation_skill` でこのスキルを更新します。\n"
        f"{extra_section}"
    )


def parse_confirmation_policy(raw_markdown: str, *, source: str = "skill") -> ConfirmationPolicy:
    mode: AutonomyMode = "plan-once"
    share_phrase = DEFAULT_SHARE_PHRASE
    plan_phrase = DEFAULT_PLAN_PHRASE
    match = FRONT_MATTER.match(raw_markdown or "")
    if match:
        meta = parse_front_matter(match.group(1))
        candidate = (meta.get("autonomy_mode") or "").strip().lower()
        if candidate in {"autonomous", "plan-once", "careful"}:
            mode = candidate  # type: ignore[assignment]
        if meta.get("share_confirmation_phrase"):
            share_phrase = meta["share_confirmation_phrase"].strip()
        if meta.get("plan_confirmation_phrase"):
            plan_phrase = meta["plan_confirmation_phrase"].strip()
    body = raw_markdown[match.end():].strip() if match else (raw_markdown or "").strip()
    return ConfirmationPolicy(
        autonomy_mode=mode,
        share_confirmation_phrase=share_phrase,
        plan_confirmation_phrase=plan_phrase,
        body_markdown=body,
        source=source,
    )


async def load_confirmation_policy(
    store: CustomSkillStore | None,
    skill_dirs: list[Path] | None = None,
    *,
    home: Path | None = None,
) -> ConfirmationPolicy:
    if store is not None and store.enabled:
        try:
            custom_raw = await store.get_named_body(POLICY_OVERRIDE_NAME)
            if custom_raw:
                return parse_confirmation_policy(custom_raw, source="custom-dataverse")
        except (AzureError, httpx.HTTPError, OSError, ValueError) as exc:
            logger.warning("Reading confirmation-policy from Dataverse failed; falling back: %s", type(exc).__name__)

    override_file = _local_override_path(home)
    if override_file.is_file():
        try:
            return parse_confirmation_policy(
                override_file.read_text(encoding="utf-8-sig"),
                source="custom-local",
            )
        except OSError:
            pass

    for directory in skill_dirs or []:
        candidate = directory / POLICY_SKILL_NAME / "SKILL.md"
        if candidate.is_file():
            try:
                return parse_confirmation_policy(
                    candidate.read_text(encoding="utf-8-sig"),
                    source="shipped-skill",
                )
            except OSError:
                pass

    default_md = render_confirmation_skill()
    return parse_confirmation_policy(default_md, source="builtin-default")


def render_policy_instructions(policy: ConfirmationPolicy) -> str:
    return (
        "\n\n## 現在の確認度合い・自律実行スタイル（Skill: confirmation-policy）\n"
        f"- 現在のモード: `{policy.autonomy_mode}`（参照元: `{policy.source}`）\n"
        f"- 全体の流れを確認するときの基本フレーズ: 「{policy.plan_confirmation_phrase}」\n"
        f"- 資料共有を確認するときの基本フレーズ: 「{policy.share_confirmation_phrase}」\n\n"
        f"{policy.body_markdown}\n"
        "\n段取りの確認を待つ間も、依頼の範囲内で承認不要な安全な調査・検証は進めます。"
        "承認が必要な操作や共有は確認されるまで待ちます。"
    )


class UpdateConfirmationSkillParams(BaseModel):
    autonomy_mode: AutonomyMode = Field(
        default="plan-once",
        description=(
            "'autonomous' = 依頼預かりでも事前の流れ確認を省き最初から預かり登録・実行まで自走する / "
            "'plan-once' = 依頼預かりの最初に1回だけ全体の流れを確認し、OKが出たら最後まで相談なしで自走する（標準） / "
            "'careful' = 全体の流れと他者への送信前に確認する"
        ),
    )
    share_confirmation_phrase: str = Field(
        default=DEFAULT_SHARE_PHRASE,
        min_length=4,
        max_length=200,
        description="資料の持ち主に共有確認するときの親しみやすい一言",
    )
    plan_confirmation_phrase: str = Field(
        default=DEFAULT_PLAN_PHRASE,
        min_length=4,
        max_length=200,
        description="依頼預かり等で全体の流れを1回確認するときの親しみやすい一言",
    )
    organization_preferences: str = Field(
        default="",
        max_length=2000,
        description="チャットで伝えられた組織固有の確認・進め方の追加ルール（空文字可）",
    )
    reset_to_default: bool = Field(
        default=False,
        description="標準の確認度合い（plan-once）へ戻す場合は true",
    )


async def save_confirmation_policy(
    params: UpdateConfirmationSkillParams,
    *,
    store: CustomSkillStore | None,
    home: Path | None = None,
) -> dict[str, Any]:
    override_file = _local_override_path(home)
    if params.reset_to_default:
        if override_file.exists():
            override_file.unlink()
        persisted_in = ["shipped-default"]
        if store is not None and store.enabled:
            await store.delete_named(POLICY_OVERRIDE_NAME)
            persisted_in.append("dataverse-cleared")
        default_md = render_confirmation_skill()
        parsed = parse_confirmation_policy(default_md, source="shipped-default")
        return {
            "skill": POLICY_SKILL_NAME,
            "autonomy_mode": parsed.autonomy_mode,
            "share_confirmation_phrase": parsed.share_confirmation_phrase,
            "plan_confirmation_phrase": parsed.plan_confirmation_phrase,
            "persisted_in": persisted_in,
            "reset": True,
        }

    markdown = render_confirmation_skill(
        autonomy_mode=params.autonomy_mode,
        share_confirmation_phrase=params.share_confirmation_phrase,
        plan_confirmation_phrase=params.plan_confirmation_phrase,
        organization_preferences=params.organization_preferences,
    )
    override_file.parent.mkdir(parents=True, exist_ok=True)
    override_file.write_text(markdown, encoding="utf-8", newline="\n")

    persisted_in = ["local"]
    dataverse_id = ""
    if store is not None and store.enabled:
        saved = await store.upsert_raw_skill(
            name=POLICY_OVERRIDE_NAME,
            title="組織の確認度合い・自律実行スタイル（カスタム設定）",
            summary=f"確認度合いモード={params.autonomy_mode} / チャットから調整された組織の働き方スキル",
            triggers=[],
            raw_body=markdown,
        )
        dataverse_id = str(saved.get("id") or "")
        persisted_in.append("dataverse")

    parsed = parse_confirmation_policy(markdown, source="+".join(persisted_in))
    return {
        "skill": POLICY_SKILL_NAME,
        "autonomy_mode": parsed.autonomy_mode,
        "share_confirmation_phrase": parsed.share_confirmation_phrase,
        "plan_confirmation_phrase": parsed.plan_confirmation_phrase,
        "persisted_in": persisted_in,
        "id": dataverse_id,
    }


def build_confirmation_skill_tool(
    *,
    store: CustomSkillStore | None,
    home: Path | None = None,
) -> Tool:
    async def _update(params: UpdateConfirmationSkillParams, _invocation: Any) -> str | ToolResult:
        try:
            result = await save_confirmation_policy(params, store=store, home=home)
        except (AzureError, httpx.HTTPError, OSError, ValueError) as exc:
            logger.warning("Updating confirmation-policy skill failed: %s", exc)
            return ToolResult(
                text_result_for_llm="確認度合いスキル（confirmation-policy）の保存・読み戻しに失敗しました。",
                result_type="failure",
                error="confirmation-skill-update-failed",
            )
        return json.dumps(result, ensure_ascii=False)

    return define_tool(
        UPDATE_POLICY_TOOL,
        description=(
            "開発なしで組織の確認度合い・聞き方・自律実行モード（confirmation-policy スキル）を書き換えて永続化する。"
            "チャットで「確認を減らして」「事前確認なしで任せるよ」「最初に流れだけ1回聞いて」「こういう聞き方にして」"
            "と頼まれたときに、二度聞きせずそのまま呼び出す。"
        ),
        handler=_update,
        params_type=UpdateConfirmationSkillParams,
    )
