#!/usr/bin/env python3
"""Publish a Foundry hosted agent as a Microsoft 365 Autopilot (digital coworker).

An Autopilot blueprint gives every hired instance its **own Entra agent user account**
(mailbox, calendar, OneDrive, Teams presence, org-chart manager): the same outcome as the
self-hosted route in self-hosted-agent.md, but the container runs on Foundry.

Performs, in order:
  1. Preflight (--check): env vars, resource-app existence,
     and - when IMAGE_MODEL_DEPLOYMENT is set - that the image deployment really exists.
  2. POST  /agents/{name}/versions          (digital_worker_type=m365) + poll until active.
  3. Enable the instance identity service principal (created disabled - troubleshooting #75).
  4. Grant "Foundry User" on the project, plus the account when image generation is on.
  5. PATCH /agents/{name}                   (authorization_schemes=[BotServiceRbac]).
  6. Configure a scheduled Foundry Monitor/Evaluations rule for production traces.
  7. POST  /agents/{name}/microsoft365/publish (publishAsAutopilot=true + accessBoundaries).

Approval in the M365 admin center and hiring in Teams stay manual - see
references/foundry-autopilot.md section 6.

Usage:
    python scripts/publish_foundry_autopilot.py --check      # preflight only, no writes
    python scripts/publish_foundry_autopilot.py              # dry-run: print request bodies
    python scripts/publish_foundry_autopilot.py --execute    # create version + patch + publish
    python scripts/publish_foundry_autopilot.py --execute --bump-version   # republish an update
    # Only after verifying the existing M365 entry is an Agent template:
    python scripts/publish_foundry_autopilot.py --execute --container-only --confirm-existing-template
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

import requests

from autopilot_monitoring import CONNECTION_VERSION, Destination, select_connection

ROLE_ALIASES = {
    "Foundry User": ("Foundry User", "Azure AI User"),
}

# Windows の既定コンソール（cp932）でも日本語・記号を落とさない（troubleshooting.md #66）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except AttributeError:
        pass

_THIS = Path(__file__).resolve()
_STANDARD_SCRIPTS: Path | None = None
for _parent in _THIS.parents:
    _cand = _parent / ".github" / "skills" / "standard" / "scripts"
    if _cand.is_dir():
        _STANDARD_SCRIPTS = _cand
        break
if _STANDARD_SCRIPTS is None:
    sys.exit("auth_helper が見つかりません（.github/skills/standard/scripts）。リポジトリ内で実行してください。")
sys.path.insert(0, str(_STANDARD_SCRIPTS))

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
ARM_SCOPE = "https://management.azure.com/.default"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
ARM_BASE = "https://management.azure.com"


def authentication():
    return importlib.import_module("auth_helper")


# Foundry gates the digital-worker surface behind this preview feature header.
DIGITAL_WORKER_HEADER = {"Foundry-Features": "DigitalWorker=V1Preview"}
ROUTINE_HEADERS = {"Foundry-Features": "Routines=V2Preview"}

# All Agent 365 MCP servers (Mail / Calendar / Teams / Word / Excel / OneDrive) live under
# this single first-party resource app, which is identical in every tenant.
A365_MCP_RESOURCE_APP_ID = "ea9ffc3e-8a23-4a7d-836d-234d7c7565c1"
A365_MCP_DEFAULT_SCOPES = [
    "McpServers.Mail.All",
    "McpServers.Calendar.All",
    "McpServers.Teams.All",
    "McpServers.OneDriveSharepoint.All",
    "McpServers.Word.All",
    "McpServers.Excel.All",
]
WORK_IQ_RESOURCE_APP_ID = "fdcc1f02-fc51-4226-8753-f668596af7f7"
WORK_IQ_SCOPES = ["WorkIQAgent.Ask", "WorkIQ.Read", "WorkIQ.Act"]
# Optional: only present in tenants that actually use Azure DevOps.
ADO_MCP_RESOURCE_APP_ID = "2a72489c-aab2-4b65-b93a-a91edccf33b8"
ADO_MCP_SCOPES = ["Ado.Mcp.Tools"]

# Without these the runtime rejects *every* inbound activity with
# "Autopilot activity authorization currently supports only access boundaries ending with
# '.developers'" and Teams stays silent. The four values are the full 1:1 + group matrix; Foundry
# decides who counts as a developer from the sender's Azure role assignments on the project
# (Microsoft.CognitiveServices/accounts/AIServices/agents/write). See troubleshooting.md #74.
AUTOPILOT_ACCESS_BOUNDARIES = [
    "read.1on1.developers",
    "write.1on1.developers",
    "read.group.developers",
    "write.group.developers",
]
FOUNDRY_MONITORING_ROLES = (
    "Reader",
    "Monitoring Metrics Publisher",
    "Log Analytics Reader",
    "Privileged Monitoring Data Reader",
)
MAIL_INVOCATION_CONTRACT = "trade-mail-v1"
MAIL_INVOCATION_TYPES = {"trade_mail_event", "trade_mail_delivery"}
MAIL_CAPABILITY_SESSION_PREFIX = "mail-capability-probe-"
MAIL_PRODUCTION_SESSION = "logic-app-mail-trigger"

AGENT_DISPLAY_NAME_MAX = 32
POLL_INTERVAL_SECONDS = 10
POLL_MAX_ATTEMPTS = 30


class PreflightError(Exception):
    """A prerequisite that would make a later write call fail."""


class FoundryRequestError(SystemExit):
    def __init__(self, method: str, url: str, status_code: int, text: str) -> None:
        self.status_code = status_code
        super().__init__(f"{method} {url} が {status_code} で失敗しました: {text}")


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def find_repo_env() -> Path | None:
    for parent in _THIS.parents:
        if (parent / ".git").exists() or (parent / ".github").is_dir():
            candidate = parent / ".env"
            if candidate.is_file():
                return candidate
    return None


def require(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        raise PreflightError(f"{name} が未設定です（.env または環境変数に設定してください）")
    return value


def graph_get(path: str) -> dict:
    token = authentication().get_token(GRAPH_SCOPE)
    resp = requests.get(f"{GRAPH_BASE}{path}", headers={"Authorization": f"Bearer {token}"}, timeout=60)
    resp.raise_for_status()
    return resp.json()


def existing_resource_app_ids(app_ids: list[str]) -> set[str]:
    """Return the subset of app_ids that has a servicePrincipal in this tenant."""
    found: set[str] = set()
    for app_id in app_ids:
        data = graph_get(f"/servicePrincipals?$filter=appId eq '{app_id}'&$select=appId")
        if data.get("value"):
            found.add(app_id)
    return found


def build_permission_scopes() -> list[dict]:
    """Request only resource apps that exist in the tenant.

    Publishing fails with `dependency_error: Resource app '<id>' does not exist in the tenant`
    when an unknown resourceAppId is requested, so the membership check runs on every publish
    (not just when troubleshooting). See references/troubleshooting.md #21.
    """
    wanted = [
        {"resourceAppId": A365_MCP_RESOURCE_APP_ID, "scopes": list(A365_MCP_DEFAULT_SCOPES)},
        {"resourceAppId": WORK_IQ_RESOURCE_APP_ID, "scopes": list(WORK_IQ_SCOPES)},
    ]
    if (os.environ.get("AZURE_DEVOPS_ORGANIZATION") or "").strip():
        wanted.append({"resourceAppId": ADO_MCP_RESOURCE_APP_ID, "scopes": list(ADO_MCP_SCOPES)})

    present = existing_resource_app_ids([entry["resourceAppId"] for entry in wanted])
    required = {
        A365_MCP_RESOURCE_APP_ID,
        WORK_IQ_RESOURCE_APP_ID,
    }
    missing = sorted(required - present)
    if missing:
        raise PreflightError(
            "必須 resource app がテナントにありません: "
            + ", ".join(missing)
            + "。Agent 365 MCP と Work IQ 第一者アプリをプロビジョニングしてください。"
        )
    kept, dropped = [], []
    for entry in wanted:
        (kept if entry["resourceAppId"] in present else dropped).append(entry)
    for entry in dropped:
        print(f"  ! resourceAppId {entry['resourceAppId']} はこのテナントに存在しないため除外しました")
    if not kept:
        raise PreflightError(
            "要求できる resource app がありません。Agent 365 の MCP 第一者アプリが"
            "テナントにプロビジョニングされているか確認してください"
        )
    return kept


def image_model_deployment() -> str:
    if os.environ.get("IMAGE_GENERATION_ENABLED", "").lower() == "false":
        return ""
    return (os.environ.get("IMAGE_MODEL_DEPLOYMENT") or "").strip()


def capability_enabled(value: object) -> bool:
    return value is True or str(value).casefold() == "true"


def assert_model_deployment_exists(
    deployment: str, *, label: str, expected_format: str, guidance: str,
    allow_model_alias: bool = False,
) -> None:
    url = (
        f"{ARM_BASE}{account_scope()}/deployments/{deployment}"
        "?api-version=2023-05-01"
    )
    resp = requests.get(
        url,
        headers={"Authorization": f"Bearer {authentication().get_token(ARM_SCOPE)}"},
        timeout=60,
    )
    if resp.status_code == 404:
        if allow_model_alias:
            endpoint = require("FOUNDRY_PROJECT_ENDPOINT")
            from urllib.parse import urlsplit

            parsed = urlsplit(endpoint)
            if parsed.scheme != "https" or not parsed.netloc:
                raise PreflightError("FOUNDRY_PROJECT_ENDPOINT must be an HTTPS Foundry URL.")
            models_url = f"{parsed.scheme}://{parsed.netloc}/openai/v1/models"
            model_response = None
            for attempt in range(3):
                candidate = authentication().get_session(FOUNDRY_SCOPE).get(models_url, timeout=60)
                model_response = candidate
                if candidate.ok:
                    break
                if candidate.status_code not in (401, 429) and candidate.status_code < 500:
                    break
                if attempt < 2:
                    print(
                        f"  ! account-level model 一覧が HTTP {candidate.status_code} のため"
                        f"再試行します ({attempt + 1}/2)"
                    )
                    time.sleep(5 * (attempt + 1))
            assert model_response is not None
            if not model_response.ok:
                raise PreflightError(
                    f"{label} '{deployment}' の account-level model 一覧を確認できませんでした: "
                    f"{model_response.status_code} {model_response.text}"
                )
            model_catalog = model_response.json()
            entries = model_catalog.get("data") or model_catalog.get("value") or []
            match = next((entry for entry in entries if entry.get("id") == deployment), None)
            capabilities = (match or {}).get("capabilities") or {}
            status = str((match or {}).get("status") or "").casefold()
            if (
                not match
                or status not in ("succeeded", "active")
                or not capability_enabled(capabilities.get("inference"))
                or not capability_enabled(capabilities.get("chat_completion"))
            ):
                raise PreflightError(f"{label} '{deployment}' が存在しません。{guidance}")
            print(f"  OK {label} '{deployment}'（account-level model / OpenAI）")
            return
        raise PreflightError(f"{label} '{deployment}' が存在しません。{guidance}")
    if not resp.ok:
        raise PreflightError(
            f"{label} '{deployment}' を確認できませんでした: {resp.status_code} {resp.text}"
        )
    props = resp.json().get("properties") or {}
    state = props.get("provisioningState")
    if state != "Succeeded":
        raise PreflightError(
            f"{label} '{deployment}' の provisioningState が {state} です"
            "（Succeeded を待ってください）"
        )
    model = (props.get("model") or {}).get("name", "?")
    actual_format = (props.get("model") or {}).get("format", "")
    if not actual_format or actual_format.casefold() != expected_format.casefold():
        raise PreflightError(
            f"{label} '{deployment}' の format が {actual_format or '不明'} です"
            f"（{expected_format} を要求）"
        )
    print(f"  OK {label} '{deployment}'（{model} / {actual_format}）")


def assert_primary_and_judge_deployments_exist() -> None:
    configured_provider = (os.environ.get("COPILOT_MODEL_PROVIDER") or "").strip()
    if not configured_provider:
        return
    provider = configured_provider.lower()
    if provider not in ("azure", "anthropic"):
        raise PreflightError("COPILOT_MODEL_PROVIDER は azure または anthropic である必要があります。")
    primary = (
        os.environ.get("AUTOPILOT_MODEL_DEPLOYMENT")
        or os.environ.get("ModelDeployment")
        or os.environ.get("AZURE_OPENAI_DEPLOYMENT")
        or ""
    ).strip()
    if not primary:
        raise PreflightError("主モデル deployment が設定されていません。")
    if provider == "azure":
        assert_model_deployment_exists(
            primary,
            label="Azure 主モデル",
            expected_format="OpenAI",
            guidance="既存の Azure OpenAI deployment 名を確認してください",
            allow_model_alias=True,
        )
        judge = (
            os.environ.get("EVAL_JUDGE_DEPLOYMENT")
            or os.environ.get("EVALUATION_JUDGE_DEPLOYMENT")
            or primary
        ).strip()
        if judge != primary:
            assert_model_deployment_exists(
                judge,
                label="評価モデル",
                expected_format="OpenAI",
                guidance="既存の OpenAI evaluation deployment 名を確認してください",
                allow_model_alias=True,
            )
        return
    assert_model_deployment_exists(
        primary,
        label="Claude 主モデル",
        expected_format="Anthropic",
        guidance="Marketplace 条件を確認し、Claude deployment を先に作成してください",
    )
    judge = (
        os.environ.get("EVAL_JUDGE_DEPLOYMENT")
        or os.environ.get("EVALUATION_JUDGE_DEPLOYMENT")
        or ""
    ).strip()
    if not judge:
        raise PreflightError(
            "Anthropic 主モデルでは進捗メッセージと評価に使う "
            "OpenAI Responses API deployment (EVAL_JUDGE_DEPLOYMENT) が必要です。"
        )
    assert_model_deployment_exists(
        judge,
        label="評価モデル",
        expected_format="OpenAI",
        guidance="prepare_first_stage.py で OpenAI evaluation deployment を作成してください",
        allow_model_alias=True,
    )


def assert_image_deployment_exists() -> None:
    """Fail before publishing when IMAGE_MODEL_DEPLOYMENT names a deployment that is not there.

    Without this the agent starts, finds no deployment behind the name and silently answers
    that it cannot draw - the failure surfaces only in Teams (→ troubleshooting.md #78).
    """
    deployment = image_model_deployment()
    if not deployment:
        print("  - IMAGE_MODEL_DEPLOYMENT 未設定のため画像生成（B17）は無効のまま発行します")
        return

    assert_model_deployment_exists(
        deployment,
        label="画像モデル",
        expected_format="OpenAI",
        guidance="先に scripts/provision_image_model.py --execute で作成してください",
    )


def assert_evaluation_queue_schema(env_path: Path | None) -> None:
    if not (
        (os.environ.get("DATAVERSE_URL") or "").strip()
        and (os.environ.get("PUBLISHER_PREFIX") or "").strip()
    ):
        return
    script = Path(__file__).resolve().parent / "setup_evaluation_dataverse.py"
    command = [sys.executable, str(script), "--check"]
    if env_path is not None:
        command.extend(["--env", str(env_path)])
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()[-1200:]
        raise PreflightError(
            "評価Hubのclaimtoken schemaが未準備です。"
            "setup_evaluation_dataverse.py を --check なしで実行してから"
            f"再配備してください。\n{detail}"
        )


def preflight(display_name: str, env_path: Path | None = None) -> list[dict]:
    print("== 事前チェック ==")
    # AZURE_AI_ACCOUNT / AZURE_AI_PROJECT are needed only after the version exists,
    # so leaving them out fails halfway through and leaves an ungranted version behind.
    for name in (
        "FOUNDRY_PROJECT_ENDPOINT",
        "AGENT_NAME",
        "AZURE_SUBSCRIPTION_ID",
        "AZURE_RESOURCE_GROUP",
        "AZURE_AI_ACCOUNT",
        "AZURE_AI_PROJECT",
    ):
        require(name)
    print("  OK 必須の環境変数")

    if len(display_name) > AGENT_DISPLAY_NAME_MAX:
        raise PreflightError(
            f"AGENT_DISPLAY_NAME は {AGENT_DISPLAY_NAME_MAX} 文字以内にしてください（現在 {len(display_name)} 文字）"
        )
    print(f"  OK 表示名 '{display_name}'（{len(display_name)}/{AGENT_DISPLAY_NAME_MAX} 文字）")

    scopes = build_permission_scopes()
    print(f"  OK 要求する resource app: {len(scopes)} 件")
    assert_primary_and_judge_deployments_exist()
    assert_image_deployment_exists()
    assert_evaluation_queue_schema(env_path)
    return scopes


def foundry_request(method: str, url: str, body: dict | None = None) -> dict:
    token = authentication().get_token(FOUNDRY_SCOPE)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", **DIGITAL_WORKER_HEADER}
    if body is not None:
        headers["Content-Type"] = "application/json"
    resp = requests.request(method, url, headers=headers, json=body, timeout=120)
    if not resp.ok:
        raise FoundryRequestError(method, url, resp.status_code, resp.text)
    return resp.json() if resp.content else {}


def read_legacy_publish_schemes(base: str, agent: str, api_version: str, *, allow_missing: bool = False) -> list[dict]:
    try:
        current = foundry_request("GET", f"{base}/agents/{agent}?api-version={api_version}")
    except FoundryRequestError as error:
        if allow_missing and error.status_code == 404:
            return []
        raise
    schemes = (current.get("agent_endpoint") or {}).get("authorization_schemes") or []
    if any(scheme.get("type") == "AccessBoundary" for scheme in schemes):
        raise PreflightError("AccessBoundary を維持できないため、旧方式の発行・更新を中止します。")
    return schemes


def schedules_enabled() -> bool:
    return (os.environ.get("SCHEDULE_ENABLED") or "").strip().lower() == "true"


def meetings_enabled() -> bool:
    return (os.environ.get("MEETING_COORDINATION_ENABLED") or "").strip().lower() == "true"


def check_meeting_routine_evidence(foundry, base: str, agent: str, version_created_at: int | None) -> None:
    proof = (os.environ.get("MEETING_ROUTINE_VERIFICATION_NAME") or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", proof):
        raise PreflightError("MEETING_ROUTINE_VERIFICATION_NAME に単発ルーチンの成功証跡を指定してください。")
    url = f"{base}/routines/{proof}"

    def read(suffix: str) -> dict:
        response = foundry.get(f"{url}{suffix}", params={"api-version": "v1"},
                               headers=ROUTINE_HEADERS, timeout=30, allow_redirects=False)
        if response.status_code != 200:
            raise PreflightError(f"単発ルーチンの成功証跡を取得できません（HTTP {response.status_code}）。")
        return response.json()

    routine = read("")
    triggers, action = routine.get("triggers") or {}, routine.get("action") or {}
    payload = action.get("input")
    args = payload.get("args") if isinstance(payload, dict) else None
    owner = args.get("owner_id") if isinstance(args, dict) else None
    if (routine.get("name") != proof or (routine.get("authorization") or {}).get("identity") != "agent"
            or len(triggers) != 1 or action.get("type") != "invoke_agent_invocations_api"
            or action.get("agent_name") != agent or action.get("agent_endpoint_id") or action.get("session_id")
            or not isinstance(payload, dict) or set(payload) != {"type", "op", "args"}
            or payload.get("type") != "schedule_op" or payload.get("op") != "list"
            or not isinstance(args, dict) or set(args) != {"owner_id"}
            or not isinstance(owner, str) or not re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", owner
            )):
        raise PreflightError("対象エージェントの安全な合成入力付き単発ルーチンを確認できません。")
    trigger_name, trigger = next(iter(triggers.items()))
    at, updated_at = trigger.get("at"), routine.get("updated_at")
    if (trigger.get("type") != "timer" or type(at) is not int or type(updated_at) is not int
            or type(version_created_at) is not int or not version_created_at <= updated_at <= at):
        raise PreflightError("現在のバージョンに対応する単発タイマーの時刻を確認できません。")
    history = read("/runs")
    runs = history.get("data") or []
    if history.get("next_link") or len(runs) != 1:
        raise PreflightError("単発ルーチンの実行履歴が1件ではありません。")
    run = runs[0]
    if (run.get("attempt_source") != "timer_delivery" or run.get("trigger_type") != "timer"
            or run.get("trigger_name") != trigger_name or run.get("scheduled_fire_at") != at
            or run.get("action_type") != action["type"] or run.get("phase") != "completed"
            or run.get("error_status_code") is not None):
        raise PreflightError("Foundry の単発タイマーから Invocations に正常配信できた証跡がありません。")


def check_meeting_deadline() -> None:
    if (os.environ.get("MEETING_GRAPH_ASSIST_ENABLED") or "").strip().lower() not in {"", "false", "true"}:
        raise PreflightError("MEETING_GRAPH_ASSIST_ENABLED は true / false を指定してください。")
    if not os.environ.get("AGENTIC_USER_ID") or not os.environ.get("ORGANIZATION_INTERNAL_DOMAINS"):
        raise PreflightError("会議調整を有効にする前に採用ユーザーと社内ドメインを設定してください。")
    base = require("FOUNDRY_PROJECT_ENDPOINT").rstrip("/")
    name = require("AGENT_NAME")
    api_version = os.getenv("FOUNDRY_API_VERSION") or "2025-11-15-preview"
    version = latest_version_number(base, name, api_version)
    if version is None:
        raise PreflightError("会議調整は採用・本人確認済みの Autopilot にのみ有効化できます。")
    current = foundry_request("GET", f"{base}/agents/{name}/versions/{version}?api-version={api_version}")
    principal = (current.get("instance_identity") or {}).get("principal_id")
    if (current.get("status") != "active" or current.get("digital_worker_type") != "m365"
            or not (current.get("blueprint") or {}).get("client_id") or not principal):
        raise PreflightError("現在の Autopilot インスタンスのマネージド ID を確認できません。")
    manual = (os.environ.get("MEETING_COORDINATION_MANUAL_ONLY") or "").strip().lower()
    if manual not in {"", "false", "true"}:
        raise PreflightError("MEETING_COORDINATION_MANUAL_ONLY は true / false を指定してください。")
    if manual == "true":
        print("  OK 手動確認専用の会議調整（Foundry Routine・無返信招待は無効）")
        return
    agent = foundry_request("GET", f"{base}/agents/{name}?api-version={api_version}")
    endpoint = agent.get("agent_endpoint") or {}
    schemes = {scheme.get("type") for scheme in endpoint.get("authorization_schemes") or []}
    if "invocations" not in (endpoint.get("protocol_configuration") or {}) or not schemes & {"Entra", "AzureRbac"}:
        raise PreflightError("会議ルーチンには既存の Entra/AzureRbac 認証付き Invocations が必要です。")
    with authentication().get_session(FOUNDRY_SCOPE) as foundry:
        check_meeting_routine_evidence(foundry, base, name, current.get("created_at"))
    print("  OK Foundry Routines / Entra Invocations（単発実行の証跡を確認）")


def mail_invocations_enabled() -> bool:
    explicit = (os.environ.get("MAIL_TRIGGER_ENABLED") or "").strip().lower()
    if explicit:
        return explicit == "true"
    return bool((os.environ.get("MAIL_TRIGGER_CONNECTION_ID") or "").strip())


def invocations_enabled() -> bool:
    return schedules_enabled() or mail_invocations_enabled() or meetings_enabled()


def container_protocols() -> list[dict]:
    version = (os.environ.get("ACTIVITY_PROTOCOL_VERSION") or "").strip() or "v1"
    protocols = [{"protocol": "activity_protocol", "version": version}]
    if invocations_enabled():
        protocols.append({"protocol": "invocations", "version": "v1"})
    return protocols


def detect_activity_protocol_version(project_root: Path) -> str:
    """The gateway posts v1 to /api/messages and 2.0.0 to /activity/messages; a mismatch is a 404
    from the container on every chat (troubleshooting.md #93)."""
    for host in sorted(project_root.glob("src/*/host_agent_server.py")):
        if '"/activity/messages"' in host.read_text(encoding="utf-8"):
            return "2.0.0"
    return "v1"


def check_work_iq_routes(project_root: Path) -> None:
    obsolete_handlers = {
        "calendar_availability.py": "read_availability",
        "calendar_writes.py": "create_with_graph|cancel_with_graph",
        "mail_writes.py": "send_with_graph",
        "copilot_brain.py": "work_iq_fallback_guidance",
    }
    for host in sorted(project_root.glob("src/*/host_agent_server.py")):
        package = host.parent
        for filename, handlers in obsolete_handlers.items():
            path = package / filename
            if path.is_file() and re.search(
                rf"^(?:async )?def (?:{handlers})\(", path.read_text(encoding="utf-8"), re.MULTILINE
            ):
                raise PreflightError(f"{filename} に旧 Work IQ → Graph 代替経路が残っています。")


def build_version_body() -> dict:
    deployment = (os.environ.get("AUTOPILOT_MODEL_DEPLOYMENT") or "").strip() or require("AZURE_OPENAI_DEPLOYMENT")
    env_vars = {"ModelDeployment": deployment}
    tenant_id = (os.environ.get("AZURE_TENANT_ID") or "").strip()
    if tenant_id:
        env_vars["CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID"] = tenant_id
        env_vars["CONNECTIONS__SERVICE_CONNECTION__SETTINGS__AUTHORITY"] = (
            f"https://login.microsoftonline.com/{tenant_id}"
        )
    toolbox = (os.environ.get("FOUNDRY_TOOLBOX_ENDPOINT") or "").strip()
    if toolbox:
        env_vars["TOOLBOX_ENDPOINT"] = toolbox
    # Each version carries its own environment. Omitting this silently drops the
    # container back to the 'responses' brain on the next republish.
    brain = (os.environ.get("TEAMMATE_BRAIN") or "").strip()
    if brain:
        env_vars["TEAMMATE_BRAIN"] = brain
    default_tz = (os.environ.get("DEFAULT_TIMEZONE") or "").strip()
    if default_tz:
        env_vars["DEFAULT_TIMEZONE"] = default_tz
    # Optional feature switches; each one is off in the container unless forwarded here.
    for name in (
        "DATAVERSE_URL", "PUBLISHER_PREFIX", "EVAL_AGENT_KEY",
        "COPILOT_MODEL_PROVIDER", "COPILOT_MODEL_ENDPOINT",
        "USAGE_WORKSPACE_ID", "USAGE_ALL_VISIBLE", "USAGE_ADMIN_IDS",
        "USAGE_PRICE_INPUT_PER_1M", "USAGE_PRICE_OUTPUT_PER_1M", "USAGE_PRICE_CACHED_PER_1M",
        "SCHEDULE_ENABLED", "MAIL_TRIGGER_ENABLED", "EMAIL_CHANNEL_ENABLED",
        "REACTIONS_ENABLED",
        "EXTERNAL_EMAIL_ENABLED", "IMAGE_GENERATION_ENABLED", "ORGANIZATION_INTERNAL_DOMAINS",
        "AGENTIC_USER_ID", "TEAMMATE_WELCOME_MESSAGE", "WORK_IQ_RUNTIME_TOOLBOX_VERSION",
        "TEAM_SHARING_MANAGER_QUERY", "OWNER_SHARING_DOCUMENT_HOSTS", "OWNER_SHARING_GRAPH_TEAMS",
        "MEETING_COORDINATION_ENABLED", "MEETING_COORDINATION_MANUAL_ONLY", "MEETING_GRAPH_ASSIST_ENABLED",
    ):
        value = (os.environ.get(name) or "").strip()
        if value:
            env_vars[name] = value
    owner_id = (os.environ.get("AGENT_OWNER_ID") or "").strip()
    if owner_id:
        env_vars["TEAMMATE_OWNER_ID"] = owner_id
    for source, target in (
        ("AGENT_OWNER_UPN", "TEAMMATE_OWNER_UPN"),
        ("AGENT_UPN", "TEAMMATE_AGENT_UPN"),
    ):
        value = (os.environ.get(source) or "").strip().lower()
        if value:
            env_vars[target] = value
    display_name = (os.environ.get("AGENT_DISPLAY_NAME") or "").strip()
    if display_name:
        env_vars["TEAMMATE_DISPLAY_NAME"] = display_name
    judge_deployment = (
        os.environ.get("EVAL_JUDGE_DEPLOYMENT")
        or os.environ.get("EVALUATION_JUDGE_DEPLOYMENT")
        or ""
    ).strip()
    if judge_deployment:
        env_vars["EVAL_JUDGE_DEPLOYMENT"] = judge_deployment
    image_deployment = image_model_deployment()
    if image_deployment:
        env_vars["IMAGE_MODEL_DEPLOYMENT"] = image_deployment

    digest = os.getenv("AGENT_IMAGE_DIGEST", "").strip()
    if digest and not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise PreflightError("AGENT_IMAGE_DIGEST must be the verified sha256 digest of the ACR build.")
    image = f"{require('ACR_LOGIN_SERVER')}/{require('AGENT_IMAGE_NAME')}"
    image += f"@{digest}" if digest else f":{os.environ.get('AGENT_IMAGE_TAG', 'latest')}"
    return {
        "definition": {
            "kind": "hosted",
            "image": image,
            "cpu": os.environ.get("AUTOPILOT_CONTAINER_CPU", "2"),
            "memory": os.environ.get("AUTOPILOT_CONTAINER_MEMORY", "4Gi"),
            "container_protocol_versions": container_protocols(),
            "environment_variables": env_vars,
        },
        # Without this flag the version is created but the M365 endpoint keeps serving the
        # last vNext version, so a redeploy silently runs old code (troubleshooting #83).
        "metadata": {"enableVnextExperience": "true"},
        "description": os.environ.get("AGENT_DESCRIPTION", "Foundry autopilot."),
        "agent_endpoint": agent_endpoint(),
        "digital_worker_type": "m365",
    }


def agent_endpoint(
    with_auth_scheme: bool = False,
    *,
    tenant_wide: bool = False,
    force_invocations: bool = False,
) -> dict:
    protocols = ["activity"]
    config: dict = {"activity": {"enable_m365_public_endpoint": True}}
    schemes = [{"type": "BotServiceTenant" if tenant_wide else "BotServiceRbac"}]
    if force_invocations or invocations_enabled():
        protocols.append("invocations")
        config["invocations"] = {}
        # Routines invoke the agent over Entra, not through Bot Service.
        schemes.append({"type": "Entra"})
    endpoint: dict = {"protocols": protocols, "protocol_configuration": config}
    if with_auth_scheme:
        endpoint["authorization_schemes"] = schemes
    return endpoint


def enable_tenant_access(base: str, agent_name: str, *, execute: bool) -> int:
    current = foundry_request("GET", f"{base}/agents/{agent_name}?api-version=v1")
    endpoint = current.get("agent_endpoint") or {}
    schemes = endpoint.get("authorization_schemes") or []
    if any(s.get("type") == "AccessBoundary" for s in schemes):
        print("既存の AccessBoundary 認可は変更しません。", file=sys.stderr)
        return 1
    approval = endpoint.get("publish_approval_status")
    if approval != "approved":
        print(
            f"M365 の公開承認が完了していません（publish_approval_status={approval!r}）。"
            "M365 管理センターで Agent template を承認してから実行してください。",
            file=sys.stderr,
        )
        return 1
    had_invocations = (
        "invocations" in (endpoint.get("protocols") or [])
        or "invocations" in (endpoint.get("protocol_configuration") or {})
        or any(s.get("type") == "Entra" for s in schemes)
    )
    desired = agent_endpoint(
        with_auth_scheme=True,
        tenant_wide=True,
        force_invocations=had_invocations,
    )
    if not execute:
        print(json.dumps({"current": endpoint, "planned": desired}, ensure_ascii=False, indent=2))
        return 0
    foundry_request("PATCH", f"{base}/agents/{agent_name}?api-version=v1", {"agent_endpoint": desired})
    updated = (foundry_request("GET", f"{base}/agents/{agent_name}?api-version=v1").get("agent_endpoint") or {})
    updated_types = {s.get("type") for s in updated.get("authorization_schemes") or []}
    expected_types = {s["type"] for s in desired["authorization_schemes"]}
    if updated_types != expected_types or set(updated.get("protocols") or []) != set(desired["protocols"]):
        print("テナント公開認可の読み戻しが期待値と一致しません。", file=sys.stderr)
        return 1
    print("OK テナント全体公開（BotServiceTenant）と Routine 認可を読み戻しました。")
    return 0


def ensure_invocations(base: str, agent_name: str, api_version: str, *, publishing: bool) -> None:
    """Expose Invocations for Logic Apps on an agent that was published without it.

    The PATCH replaces protocol_configuration wholesale, and access_boundaries cannot be patched
    back, so it only runs right before a publish, which puts the boundaries back and keeps
    Invocations (verified 2026-09-25, troubleshooting #88).
    """
    current = foundry_request("GET", f"{base}/agents/{agent_name}?api-version={api_version}")
    endpoint = current.get("agent_endpoint") or {}
    has_route = "invocations" in (endpoint.get("protocol_configuration") or {})
    schemes = endpoint.get("authorization_schemes") or []
    has_entra = any(s.get("type") == "Entra" for s in schemes)
    tenant_wide = any(s.get("type") == "BotServiceTenant" for s in schemes)
    if has_route and has_entra:
        print("  OK Invocations は公開済みです")
        return
    if not publishing:
        print(
            "  ! Invocations がまだ公開されていません。--container-only を外して --bump-version で"
            "一度発行してください（PATCH だけでは Teams が無応答になる。troubleshooting.md #88）。"
        )
        return
    foundry_request(
        "PATCH",
        f"{base}/agents/{agent_name}?api-version={api_version}",
        {"agent_endpoint": agent_endpoint(with_auth_scheme=True, tenant_wide=tenant_wide)},
    )
    print("  OK Invocations を公開しました（続く発行で access_boundaries が戻ります）")


def build_publish_body(display_name: str, scopes: list[dict], app_version: str, blueprint_client_id: str) -> dict:
    body = {
        "agentDisplayName": display_name,
        "publishAsAutopilot": True,
        "publishScope": os.environ.get("AUTOPILOT_PUBLISH_SCOPE", "Tenant"),
        "appVersion": app_version,
        "accessBoundaries": list(AUTOPILOT_ACCESS_BOUNDARIES),
        "canRespondWithoutMention": True,
        "shortDescription": os.environ.get("AGENT_DESCRIPTION_SHORT", f"{display_name} (Foundry Autopilot)"),
        "fullDescription": os.environ.get("AGENT_DESCRIPTION_FULL", f"{display_name} - AI teammate."),
        "developerName": require("DEVELOPER_NAME"),
        "developerWebsiteUrl": require("DEVELOPER_WEBSITE_URL"),
        "privacyUrl": require("DEVELOPER_PRIVACY_URL"),
        "termsOfUseUrl": require("DEVELOPER_TERMS_URL"),
        "optionalPermissionScopes": scopes,
    }
    body["useAgenticUserTemplate"] = True
    body["agenticUserTemplate"] = {
        "Id": "digitalWorkerTemplate",
        "File": "agenticUserTemplateManifest.json",
        "SchemaVersion": "0.1.0-preview",
        "AgentIdentityBlueprintId": blueprint_client_id,
        "CommunicationProtocol": "activityProtocol",
    }
    return body


def require_blueprint_client_id(value: object) -> str:
    if isinstance(value, str):
        try:
            parsed = uuid.UUID(value)
        except ValueError:
            pass
        else:
            if parsed.int != 0 and str(parsed) == value.lower():
                return value
    raise SystemExit(
        "有効な blueprint.client_id がありません。通常の Agent としては発行しません。"
        "Autopilot version の blueprint を確認してください（troubleshooting.md #91）"
    )


def assert_autopilot_version_body(body: dict) -> None:
    endpoint = body.get("agent_endpoint") or {}
    activity = (endpoint.get("protocol_configuration") or {}).get("activity") or {}
    environment = (body.get("definition") or {}).get(
        "environment_variables"
    ) or {}
    reserved = sorted(
        name
        for name in environment
        if name.upper().startswith("AGENT_")
        or name.upper().startswith("FOUNDRY_")
    )
    if reserved:
        raise SystemExit(
            "Foundry にプラットフォーム予約変数を明示転送できません: "
            + ", ".join(reserved)
        )
    if not (
        body.get("digital_worker_type") == "m365"
        and (body.get("definition") or {}).get("kind") == "hosted"
        and (body.get("metadata") or {}).get("enableVnextExperience") == "true"
        and "activity" in (endpoint.get("protocols") or [])
        and activity.get("enable_m365_public_endpoint") is True
    ):
        raise SystemExit("Autopilot 用の version 定義ではありません。通常デプロイは行いません。")


def assert_autopilot_body(body: dict, blueprint_client_id: str) -> None:
    """Refuse to send a publish that would land as an ordinary agent (troubleshooting #91)."""
    blueprint = require_blueprint_client_id(blueprint_client_id)
    template = body.get("agenticUserTemplate")
    expected = {
        "Id": "digitalWorkerTemplate",
        "File": "agenticUserTemplateManifest.json",
        "SchemaVersion": "0.1.0-preview",
        "AgentIdentityBlueprintId": blueprint,
        "CommunicationProtocol": "activityProtocol",
    }
    if not (
        body.get("publishAsAutopilot") is True
        and body.get("useAgenticUserTemplate") is True
        and isinstance(template, dict)
        and all(template.get(key) == value for key, value in expected.items())
    ):
        raise SystemExit(
            "Autopilot の発行指定または同じ version の blueprint が一致しません。"
            "Agent template ではない発行を中止しました（troubleshooting.md #91）"
        )


def bump_patch(version: str) -> str:
    parts = (version or "1.0.0").split(".")
    while len(parts) < 3:
        parts.append("0")
    try:
        parts[2] = str(int(parts[2]) + 1)
    except ValueError:
        raise PreflightError(f"TEAMS_APP_VERSION '{version}' を解釈できません（x.y.z 形式にしてください）")
    return ".".join(parts[:3])


def write_env_value(env_path: Path, key: str, value: str) -> None:
    """Persist the published version so the next republish starts from the right number."""
    if not env_path.is_file():
        return
    lines = env_path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[index] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def enable_instance_identity(app_id: str) -> None:
    """Foundry creates the per-agent AgentIdentity principal disabled, so every token request
    fails with AADSTS7000112 until it is enabled. See troubleshooting.md #75."""
    token = authentication().get_token(GRAPH_SCOPE)
    headers = {"Authorization": f"Bearer {token}"}
    lookup = requests.get(
        f"https://graph.microsoft.com/beta/servicePrincipals(appId='{app_id}')"
        "?$select=id,accountEnabled,displayName",
        headers=headers,
        timeout=60,
    )
    if not lookup.ok:
        print(f"  ! agent identity SP ({app_id}) を取得できませんでした: {lookup.status_code}")
        return
    principal = lookup.json()
    if principal.get("accountEnabled"):
        print(f"  OK agent identity SP は有効です（{principal.get('displayName')}）")
        return
    patch = requests.patch(
        f"https://graph.microsoft.com/beta/servicePrincipals/{principal['id']}",
        headers={**headers, "Content-Type": "application/json"},
        json={"accountEnabled": True},
        timeout=60,
    )
    if patch.status_code in (200, 204):
        print(f"  OK agent identity SP を有効化しました（{principal.get('displayName')}）")
    else:
        raise SystemExit(
            "agent identity SP を有効化できませんでした"
            f"（{patch.status_code} {patch.text}）。Application Administrator 相当の権限が要ります"
        )


def latest_version_number(base: str, agent_name: str, api_version: str) -> int | None:
    try:
        listed = foundry_request("GET", f"{base}/agents/{agent_name}/versions?api-version={api_version}")
    except FoundryRequestError as exc:
        if exc.status_code == 404:
            return None  # first publish: the agent does not exist yet
        raise
    items = listed.get("data") or listed.get("value") or []
    numbers = [int(item["version"]) for item in items if str(item.get("version", "")).isdigit()]
    return max(numbers) if numbers else None


def list_sessions(base: str, agent_name: str) -> list[dict]:
    """Every session; the API pages at 20 by default, so a single GET misses the newest ones."""
    url = f"{base}/agents/{agent_name}/endpoint/sessions?api-version=v1&limit=100"
    sessions: list[dict] = []
    after = ""
    while True:
        page = foundry_request("GET", url + (f"&after={after}" if after else ""))
        sessions += page.get("data") or page.get("value") or []
        after = page.get("last_id") or ""
        if not page.get("has_more") or not after:
            return sessions


def probe_mail_invocation_contract(base: str, agent_name: str) -> None:
    token = authentication().get_token(FOUNDRY_SCOPE)
    probe_session = f"{MAIL_CAPABILITY_SESSION_PREFIX}{uuid.uuid4()}"
    endpoint = (
        f"{base}/agents/{agent_name}/endpoint/protocols/invocations"
        f"?api-version=v1&agent_session_id={probe_session}"
    )
    try:
        response = requests.post(
            endpoint,
            headers={"Authorization": f"Bearer {token}"},
            json={"type": "trade_mail_capabilities"},
            timeout=60,
        )
    finally:
        cleanup = requests.post(
            (
                f"{base}/agents/{agent_name}/endpoint/sessions/"
                f"{probe_session}:stop?api-version=v1"
            ),
            headers={"Authorization": f"Bearer {token}"},
            timeout=60,
        )
        if not cleanup.ok and cleanup.status_code != 404:
            raise PreflightError(
                "Mail capability probe session を停止できませんでした: "
                f"{cleanup.status_code} {cleanup.text[:600]}"
            )
    if not response.ok:
        raise PreflightError(
            "新しい version の mail Invocations を確認できませんでした: "
            f"{response.status_code} {response.text[:1200]}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise PreflightError(
            "Mail capability probe が JSON を返しませんでした。"
        ) from exc
    if (
        payload.get("contract") != MAIL_INVOCATION_CONTRACT
        or payload.get("implemented") is not True
        or not MAIL_INVOCATION_TYPES.issubset(
            set(payload.get("types") or [])
        )
    ):
        raise PreflightError(
            "新しい version が mail invocation contract を実装していません: "
            f"{json.dumps(payload, ensure_ascii=False)}"
        )


def recycle_stale_sessions(
    base: str,
    agent_name: str,
    version: str,
    *,
    delete: bool,
    stop_warm: bool = False,
) -> None:
    """Sessions are bound to the version they were created on, so existing chats keep old code."""
    url = f"{base}/agents/{agent_name}/endpoint/sessions"
    stale = [
        s for s in list_sessions(base, agent_name)
        if s.get("status") != "deleted"
        and str((s.get("version_indicator") or {}).get("agent_version")) != str(version)
    ]
    print(f"\n== セッション: 古い version に固定されたもの {len(stale)} 件 ==")
    for session in stale:
        pinned = (session.get("version_indicator") or {}).get("agent_version")
        session_id = session["agent_session_id"]
        production_mail_session = session_id == MAIL_PRODUCTION_SESSION
        probe_session = session_id.startswith(
            MAIL_CAPABILITY_SESSION_PREFIX
        )
        if production_mail_session:
            print(
                f"  保持 {session_id[:12]}…（version {pinned}）。"
                "Logic App をDisabled化してrun drain後、"
                "provision_mail_trigger.py で計画切替してください。"
            )
        elif delete or probe_session:
            foundry_request("DELETE", f"{url}/{session_id}?api-version=v1")
            print(f"  削除 {session_id[:12]}…（version {pinned}）")
        elif stop_warm and session.get("stopped_at") is None:
            foundry_request("POST", f"{url}/{session_id}:stop?api-version=v1", {})
            print(f"  停止（$HOME 保持） {session_id[:12]}…（version {pinned}）")
        else:
            print(f"  残存 {session_id[:12]}…（version {pinned}）")
    if any(
        not (
            session["agent_session_id"] == MAIL_PRODUCTION_SESSION
            or session["agent_session_id"].startswith(
                MAIL_CAPABILITY_SESSION_PREFIX
            )
        )
        for session in stale
    ) and not delete and not stop_warm:
        print(
            "  ! このままだと既存のチャットは古いコードで動き続けます。"
            "--stop-stale-sessions（$HOME 保持）または --recycle-sessions で切り替えてください（troubleshooting.md #83）。"
        )


def validate_mail_and_recycle_sessions(
    base: str,
    agent_name: str,
    version: str,
    *,
    delete: bool,
    stop_warm: bool = False,
) -> bool:
    if mail_invocations_enabled():
        try:
            probe_mail_invocation_contract(base, agent_name)
        except (PreflightError, requests.RequestException) as exc:
            print(
                "新しい version のmail contract検証に失敗しました。"
                f"既存mail sessionを保持します: {exc}",
                file=sys.stderr,
            )
            return False
    if stop_warm:
        recycle_stale_sessions(
            base,
            agent_name,
            version,
            delete=delete,
            stop_warm=True,
        )
    else:
        recycle_stale_sessions(
            base,
            agent_name,
            version,
            delete=delete,
        )
    return True


def wait_until_active(base: str, agent_name: str, version: str, api_version: str) -> dict:
    url = f"{base}/agents/{agent_name}/versions/{version}?api-version={api_version}"
    for attempt in range(POLL_MAX_ATTEMPTS):
        payload = foundry_request("GET", url)
        status = payload.get("status", "unknown")
        print(f"  status={status} ({attempt + 1}/{POLL_MAX_ATTEMPTS})")
        if status == "active":
            return payload
        if status == "failed":
            raise SystemExit(f"agent version のプロビジョニングが失敗しました: {json.dumps(payload, ensure_ascii=False)}")
        time.sleep(POLL_INTERVAL_SECONDS)
    raise SystemExit("agent version が時間内に active になりませんでした")


def grant_role(principal_id: str, role_name: str, scope: str) -> None:
    """Assign a built-in role to the instance identity at *scope*."""
    token = authentication().get_token(ARM_SCOPE)
    headers = {"Authorization": f"Bearer {token}"}
    definitions = []
    for candidate in ROLE_ALIASES.get(role_name, (role_name,)):
        roles = requests.get(
            f"{ARM_BASE}{scope}/providers/Microsoft.Authorization/roleDefinitions"
            f"?api-version=2022-04-01&$filter=roleName eq '{candidate}'",
            headers=headers,
            timeout=60,
        )
        roles.raise_for_status()
        definitions = roles.json().get("value", [])
        if definitions:
            break
    if not definitions:
        alternatives = " / ".join(ROLE_ALIASES.get(role_name, (role_name,)))
        raise SystemExit(f"'{alternatives}' ロール定義が見つかりませんでした")
    definition_id = definitions[0]["id"]

    assignment_id = str(uuid.uuid4())
    body = {"properties": {"roleDefinitionId": definition_id, "principalId": principal_id}}
    resp = requests.put(
        f"{ARM_BASE}{scope}/providers/Microsoft.Authorization/roleAssignments/{assignment_id}"
        "?api-version=2022-04-01",
        headers={**headers, "Content-Type": "application/json"},
        json=body,
        timeout=60,
    )
    if resp.status_code in (200, 201):
        print(f"  OK {role_name} ロールを付与しました")
    elif resp.status_code == 409 or "RoleAssignmentExists" in resp.text:
        print(f"  OK {role_name} ロールは付与済みです")
    else:
        raise SystemExit(f"ロール付与に失敗しました: {resp.status_code} {resp.text}")


def account_scope() -> str:
    return (
        f"/subscriptions/{require('AZURE_SUBSCRIPTION_ID')}"
        f"/resourceGroups/{require('AZURE_RESOURCE_GROUP')}"
        f"/providers/Microsoft.CognitiveServices/accounts/{require('AZURE_AI_ACCOUNT')}"
    )


def grant_instance_roles(principal_id: str) -> None:
    grant_role(principal_id, "Foundry User", f"{account_scope()}/projects/{require('AZURE_AI_PROJECT')}")
    if image_model_deployment():
        # The grant above lands on the project, but the image API is served by the account
        # itself - a parent of that scope. Verified 2026-09-20: the narrower "Cognitive
        # Services OpenAI User" is not enough on a kind=AIServices account.
        grant_role(principal_id, "Foundry User", account_scope())


def project_scope() -> str:
    return f"{account_scope()}/projects/{require('AZURE_AI_PROJECT')}"


def project_managed_identity_principal_id() -> str:
    with authentication().get_session(ARM_SCOPE) as arm:
        resp = arm.get(f"{ARM_BASE}{project_scope()}",
                       params={"api-version": "2026-05-01"}, timeout=60)
    resp.raise_for_status()
    principal_id = (resp.json().get("identity") or {}).get("principalId")
    if not principal_id:
        raise PreflightError("Foundry project の system-assigned managed identity を確認できません")
    return principal_id


def configured_registry_scope() -> str:
    configured_resource_id = (os.environ.get("ACR_RESOURCE_ID") or "").strip()
    if configured_resource_id:
        if not re.fullmatch(r"/subscriptions/[a-f0-9-]{36}/resourceGroups/[\w.()-]+/providers/"
                            r"Microsoft\.ContainerRegistry/registries/[A-Za-z0-9]+", configured_resource_id, re.I):
            raise PreflightError("ACR_RESOURCE_ID は Azure Container Registry の ARM ID でなければなりません。")
        return configured_resource_id
    name = require("AZURE_CONTAINER_REGISTRY")
    server = (os.environ.get("ACR_LOGIN_SERVER") or "").strip().casefold()
    url = (
        f"{ARM_BASE}/subscriptions/{require('AZURE_SUBSCRIPTION_ID')}"
        "/providers/Microsoft.ContainerRegistry/registries?api-version=2023-07-01"
    )
    matches = []
    while url:
        if not url.startswith(ARM_BASE + "/"):
            raise PreflightError("ACR 一覧の継続 URL が ARM ではありません。")
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {authentication().get_token(ARM_SCOPE)}"},
            timeout=60,
        )
        resp.raise_for_status()
        payload = resp.json()
        matches.extend(
            item for item in payload.get("value", [])
            if item.get("name") == name
            or (server and (item.get("properties") or {}).get("loginServer", "").casefold() == server)
        )
        url = payload.get("nextLink") or ""
    scopes = {item.get("id") for item in matches if item.get("id")}
    if len(scopes) != 1:
        raise PreflightError(
            f"ACR '{name}' をサブスクリプション内で一意に解決できませんでした"
        )
    return scopes.pop()


def monitoring_plan(arm, project: str, requested: str) -> tuple[str, str, dict | None]:
    connection = select_connection(arm, project)
    if connection is None and not requested:
        raise PreflightError("Application Insights 未接続です。承認済みの Workspace ベース component の ARM ID を "
                             "FOUNDRY_INSIGHTS_RESOURCE_ID または --insights-resource-id に指定してください。")
    current = connection["properties"] if connection else {}
    target = current["target"] if connection else requested
    if requested and target.casefold() != requested.casefold():
        raise PreflightError("既存の Application Insights 接続先が指定と異なります。上書きしません。")
    connection_id = connection["id"] if connection else f"{project}/connections/telemetry"
    if not re.fullmatch(re.escape(project) + r"/connections/[\w.-]+", connection_id, re.I):
        raise PreflightError("プロジェクト外の Application Insights 接続は変更できません。")
    if connection is None:
        existing = arm.get(f"{ARM_BASE}{connection_id}", params={"api-version": CONNECTION_VERSION}, timeout=60)
        if existing.status_code != 404:
            existing.raise_for_status()
            raise PreflightError("telemetry という名前の別の接続があります。上書きしません。")
    _, component = Destination.from_component(arm, target)
    if current.get("authType") == "ProjectManagedIdentity":
        return "reuse", connection_id, None
    metadata = dict(current.get("metadata") or {})
    if not metadata.get("ApplicationInsightsConnectionString"):
        connection_string = component.get("ConnectionString")
        if not connection_string:
            raise PreflightError("Application Insights component の接続情報を取得できません。")
        metadata["ApplicationInsightsConnectionString"] = connection_string
    metadata.setdefault("ApiType", "Azure")
    metadata.setdefault("ResourceId", target)
    properties = {"target": target, "category": "AppInsights", "authType": "ProjectManagedIdentity",
                  "isSharedToAll": current.get("isSharedToAll", False), "metadata": metadata}
    if "isDefault" in current:
        properties["isDefault"] = current["isDefault"]
    return ("update" if connection else "create"), connection_id, properties


def ensure_app_insights_connection(principal_id: str, requested: str = "", *, execute: bool = True) -> None:
    project = project_scope()
    with authentication().get_session(ARM_SCOPE) as arm:
        action, connection_id, properties = monitoring_plan(arm, project, requested)
        if not execute:
            print(f"Application Insights: {action}; 適用時はこの接続先に project managed identity の監視ロールを付与。")
            return
        if properties is not None:
            response = arm.put(f"{ARM_BASE}{connection_id}", params={"api-version": CONNECTION_VERSION},
                               headers={"If-None-Match": "*"} if action == "create" else {},
                               json={"properties": properties}, timeout=60)
            response.raise_for_status()
            updated = select_connection(arm, project)
            if (updated is None or updated["id"].casefold() != connection_id.casefold()
                    or updated["properties"].get("authType") != "ProjectManagedIdentity"
                    or updated["properties"].get("target", "").casefold() != properties["target"].casefold()):
                raise PreflightError("Application Insights connection の保存後の読み戻しが一致しません。")
        destination = Destination.from_project(arm, project)
    for role in FOUNDRY_MONITORING_ROLES:
        grant_role(principal_id, role, destination.component_id)
    print("Application Insights connection を読み戻しました。新規 Teams ターンのログ照合は別途実行します。")


def ensure_hosted_agent_project_access() -> str:
    """Grant the project-wide identities used by ACR pulls and Foundry trace evaluation."""
    principal_id = project_managed_identity_principal_id()
    grant_role(principal_id, "Foundry User", account_scope())
    grant_role(principal_id, "AcrPull", configured_registry_scope())
    ensure_app_insights_connection(principal_id, os.environ.get("FOUNDRY_INSIGHTS_RESOURCE_ID", "").strip())
    return principal_id


def configure_foundry_evaluation(env_path: Path) -> None:
    """Idempotently create/update the hosted-agent scheduled trace evaluation."""
    script = Path(__file__).resolve().with_name("setup_foundry_evaluation.py")
    command = [
        sys.executable,
        str(script),
        "--execute",
        "--mode",
        "scheduled",
        "--env",
        str(env_path),
    ]
    for attempt in range(3):
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        stdout = result.stdout if isinstance(result.stdout, str) else ""
        stderr = result.stderr if isinstance(result.stderr, str) else ""
        if stdout:
            print(stdout, end="" if stdout.endswith("\n") else "\n")
        if stderr:
            print(stderr, file=sys.stderr, end="" if stderr.endswith("\n") else "\n")
        if result.returncode == 0:
            return
        transient = "The project managed identity could not access the project" in stdout + stderr
        if not transient or attempt == 2:
            break
        delay = 30 * (attempt + 1)
        print(f"  ! Foundry RBAC の反映待ちです。{delay} 秒後に評価設定を再試行します")
        time.sleep(delay)
    raise PreflightError(
        "Foundry Monitor/Evaluations の自動構成に失敗しました。"
        "setup_foundry_evaluation.py --check の結果を確認してください。"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="事前チェックだけ行い、何も変更しない")
    parser.add_argument("--execute", action="store_true", help="実際に agent version 作成・PATCH・発行を行う")
    parser.add_argument(
        "--bump-version",
        action="store_true",
        help="TEAMS_APP_VERSION の patch を +1 して発行する（再発行時は必須。同じバージョンは拒否される）",
    )
    parser.add_argument(
        "--container-only",
        action="store_true",
        help="確認済みの既存 Agent template のコードだけ更新する（初回公開・通常 Agent の修復には使用不可）",
    )
    parser.add_argument(
        "--confirm-existing-template",
        action="store_true",
        help="対象が M365 管理センターで Agent template として承認・採用可能であることを確認済みと宣言する",
    )
    parser.add_argument(
        "--recycle-sessions",
        action="store_true",
        help="古い version に固定されたセッションを削除する（$HOME の作業状態は消える）",
    )
    parser.add_argument(
        "--stop-stale-sessions",
        action="store_true",
        help="$HOME を消さずに、稼働中（stopped_at 未設定）の旧版セッションの compute だけ停止して最新版へ昇格させる",
    )
    parser.add_argument("--env", type=Path, help=".env のパス（既定はリポジトリ ルート）")
    parser.add_argument(
        "--enable-tenant-access",
        action="store_true",
        help="M365 承認済みの既存 Autopilot を BotServiceTenant（Routine 有効時は +Entra）へ切り替え、読み戻す",
    )
    parser.add_argument("--monitor-only", action="store_true", help="監視接続だけを計画・修復（コンテナーや M365 は変更しない）")
    parser.add_argument("--insights-resource-id", help="未接続時の承認済み Application Insights component の ARM ID")
    args = parser.parse_args()
    if args.enable_tenant_access and (
        args.monitor_only or args.container_only or args.bump_version or args.recycle_sessions or args.check
    ):
        parser.error("--enable-tenant-access は他の発行・監視オプションと同時に指定できません。")
    if args.monitor_only and (args.container_only or args.bump_version or args.recycle_sessions or args.check):
        parser.error("--monitor-only は発行オプションと一緒に指定できません。確認のみなら --execute を付けないでください。")
    if args.insights_resource_id and not args.monitor_only:
        parser.error("--insights-resource-id は --monitor-only と一緒に指定してください。")
    if args.container_only and not args.confirm_existing_template:
        parser.error(
            "--container-only は確認済みの既存 Agent template 専用です。"
            "確認後に --confirm-existing-template を指定するか、通常の Autopilot 発行を実行してください。"
        )
    if args.confirm_existing_template and not args.container_only:
        parser.error("--confirm-existing-template は --container-only と組み合わせてください。")
    if args.container_only and args.bump_version:
        parser.error("--container-only と --bump-version は同時に指定できません。")

    env_path = args.env or find_repo_env() or Path(".env")
    if not args.monitor_only and not args.enable_tenant_access:
        from check_copilot_harness import require_project

        require_project(env_path.resolve().parent)
    load_env(env_path)
    if args.enable_tenant_access:
        base = require("FOUNDRY_PROJECT_ENDPOINT").rstrip("/")
        agent_name = require("AGENT_NAME")
        return enable_tenant_access(base, agent_name, execute=args.execute)
    if (
        args.execute
        and not args.monitor_only
        and (os.environ.get("AGENT_IMAGE_TAG") or "").strip() in {"", "latest"}
    ):
        raise SystemExit(
            "AGENT_IMAGE_TAG が一意ではありません。build_autopilot_image.py と同じ非 latest タグを "
            "同じプロセスで環境変数に設定してから --execute してください。"
        )
    if args.monitor_only:
        try:
            owner_id = require("AGENT_OWNER_ID")
            with authentication().get_session(GRAPH_SCOPE) as graph:
                owner = graph.get(f"{GRAPH_BASE}/me", params={"$select": "id"}, timeout=60)
                owner.raise_for_status()
                if owner.json()["id"].casefold() != owner_id.casefold():
                    raise PreflightError("監視の操作主体が設定された開発者本人ではありません。")
            requested = args.insights_resource_id or os.environ.get("FOUNDRY_INSIGHTS_RESOURCE_ID", "").strip()
            ensure_app_insights_connection(project_managed_identity_principal_id(), requested, execute=args.execute)
        except requests.RequestException as error:
            status = error.response.status_code if error.response is not None else "connection failure"
            print(f"監視の読み取り・修復が失敗しました: {status}", file=sys.stderr)
            return 2
        except (KeyError, ValueError, PreflightError) as error:
            print(f"監視の読み取り・修復が失敗しました: {error}", file=sys.stderr)
            return 2
        return 0
    if not (os.environ.get("ACTIVITY_PROTOCOL_VERSION") or "").strip():
        os.environ["ACTIVITY_PROTOCOL_VERSION"] = detect_activity_protocol_version(env_path.resolve().parent)
    print(f"  activity_protocol={os.environ['ACTIVITY_PROTOCOL_VERSION']}")

    try:
        check_work_iq_routes(env_path.resolve().parent)
        display_name = require("AGENT_DISPLAY_NAME")
        scopes = preflight(display_name, env_path)
        version_body = build_version_body()
        assert_autopilot_version_body(version_body)
        if meetings_enabled():
            check_meeting_deadline()
        app_version = os.environ.get("TEAMS_APP_VERSION", "1.0.0")
        if args.bump_version:
            app_version = bump_patch(app_version)
            print(f"  OK appVersion を {app_version} へ上げます")
        publish_body = (
            None if args.container_only
            else build_publish_body(display_name, scopes, app_version, "<blueprint client id of the new version>")
        )
        if args.check:
            with authentication().get_session(ARM_SCOPE) as arm:
                monitoring_plan(arm, project_scope(), os.environ.get("FOUNDRY_INSIGHTS_RESOURCE_ID", "").strip())
            print("  OK Application Insights の接続先とワークスペース")
    except requests.RequestException as error:
        status = error.response.status_code if error.response is not None else "connection failure"
        print(f"事前チェックに失敗しました: {status}", file=sys.stderr)
        return 2
    except (OSError, PreflightError, ValueError) as exc:
        print(f"事前チェックに失敗しました: {exc}", file=sys.stderr)
        return 1

    if args.check:
        return 0

    base = require("FOUNDRY_PROJECT_ENDPOINT").rstrip("/")
    agent_name = require("AGENT_NAME")
    api_version = os.environ.get("FOUNDRY_API_VERSION", "2025-11-15-preview")

    if not args.execute:
        print("\n== dry-run（--execute で実行）==")
        print("POST /agents/{name}/versions:")
        print(json.dumps(version_body, ensure_ascii=False, indent=2))
        if publish_body is not None:
            print("POST /agents/{name}/microsoft365/publish:")
            print(json.dumps(publish_body, ensure_ascii=False, indent=2))
        return 0

    try:
        read_legacy_publish_schemes(base, agent_name, api_version, allow_missing=not args.container_only)
    except PreflightError as error:
        print(str(error), file=sys.stderr)
        return 1
    ensure_hosted_agent_project_access()

    previous = latest_version_number(base, agent_name, api_version)
    if args.container_only and previous is None:
        print(
            "既存 version がないため --container-only は使用できません。Autopilot の初回発行が必要です。",
            file=sys.stderr,
        )
        return 1
    print("\n== Autopilot agent version を作成します ==")
    created = foundry_request(
        "POST", f"{base}/agents/{agent_name}/versions?api-version={api_version}", version_body
    )
    version = created["version"]
    print(f"  version={version} blueprint={created.get('blueprint_reference', {}).get('blueprint_id')}")
    if previous is not None and int(version) <= previous:
        # An identical body is deduplicated, so a rebuilt image behind the same tag never runs.
        print(
            f"  NG 定義が前回と同一なので新しい version が作られませんでした（既存 {previous}）。\n"
            "     イメージを更新したなら AGENT_IMAGE_TAG をビルドごとに一意にしてください（troubleshooting.md #83）。",
            file=sys.stderr,
        )
        return 1
    if created.get("status") != "active":
        created = wait_until_active(base, agent_name, version, api_version)
    blueprint_client_id = require_blueprint_client_id((created.get("blueprint") or {}).get("client_id"))

    identity = created.get("instance_identity") or {}
    print("\n== agent identity を確認します ==")
    if identity.get("client_id"):
        enable_instance_identity(identity["client_id"])
        # setup_agent_dataverse_user.py gives this identity its evaluation-hub application user.
        write_env_value(env_path, "AGENT_IDENTITY_CLIENT_ID", identity["client_id"])
    else:
        print("  ! instance_identity.client_id が返っていません。AADSTS7000112 が出たら troubleshooting.md #75")
    grant_instance_roles(identity["principal_id"])

    print("\n== Foundry Monitor/Evaluations を構成します ==")
    try:
        configure_foundry_evaluation(env_path)
    except PreflightError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print("\n== BotServiceRbac を確認します ==")
    # authorization_schemes is an agent-level setting, so it survives new versions.
    # PATCH replaces agent_endpoint wholesale and access_boundaries cannot be
    # patched back, so an unconditional PATCH silences Teams (troubleshooting #77).
    try:
        schemes = read_legacy_publish_schemes(base, agent_name, api_version)
    except PreflightError as error:
        print(str(error), file=sys.stderr)
        return 1
    if any(scheme.get("type") in {"BotServiceRbac", "BotServiceTenant"} for scheme in schemes):
        print("  OK 既に設定済みなので PATCH をスキップします")
    else:
        if args.container_only:
            print(
                "  NG container-only の前提となる BotServiceRbac / BotServiceTenant がありません。"
                "access_boundaries を復元できる通常 publish を先に実行してください。",
                file=sys.stderr,
            )
            return 1
        foundry_request(
            "PATCH",
            f"{base}/agents/{agent_name}?api-version={api_version}",
            {"agent_endpoint": agent_endpoint(with_auth_scheme=True)},
        )
        print("  OK")

    if invocations_enabled():
        print("\n== Logic Apps の受け口（Invocations）を確認します ==")
        ensure_invocations(base, agent_name, api_version, publishing=not args.container_only)

    if args.container_only:
        if not validate_mail_and_recycle_sessions(
            base,
            agent_name,
            version,
            delete=args.recycle_sessions,
            stop_warm=args.stop_stale_sessions,
        ):
            return 1
        print("\n--container-only なので M365 への再発行は行いません。")
        return 0

    print("\n== Autopilot として M365 に発行します ==")
    publish_body = build_publish_body(display_name, scopes, app_version, blueprint_client_id)
    assert_autopilot_body(publish_body, blueprint_client_id)
    published = foundry_request(
        "POST", f"{base}/agents/{agent_name}/microsoft365/publish?api-version={api_version}", publish_body
    )
    if not published.get("teamsAppId") or not published.get("titleId"):
        raise SystemExit(
            "公開応答に teamsAppId / titleId がありません。Agent template の公開は未確認です。"
            "M365 管理センターで状態を確認してください。通常 Agent へのフォールバックは行いません。"
        )
    print(f"  teamsAppId={published.get('teamsAppId')} titleId={published.get('titleId')}")
    write_env_value(env_path, "TEAMS_APP_VERSION", app_version)
    (env_path.parent / "autopilot-publication.json").write_text(
        json.dumps({
            "agentName": agent_name, "version": str(version), "blueprintClientId": blueprint_client_id,
            "teamsAppId": published["teamsAppId"], "titleId": published["titleId"],
        }, indent=2) + "\n", encoding="utf-8",
    )
    if not validate_mail_and_recycle_sessions(
        base,
        agent_name,
        version,
        delete=args.recycle_sessions,
        stop_warm=args.stop_stale_sessions,
    ):
        return 1

    print(
        "\n公開要求を送信しました。Agent template としての利用開始は未確認です。次の確認を必須とします:\n"
        "  1. M365 管理センター → エージェント → すべてのエージェント → Requests → 表示名の行（Agent template、Pending activate）\n"
        "     → Publish ウィザード: Activate の対象（All users など）→ ポリシー → Grant admin consent → Publish\n"
        "  2. Teams デスクトップ → アプリ → Agents for your team → インスタンスを作成（上司を指定）\n"
        "     Registry の AGENT_NAME の行は Foundry の自動登録。削除も Block もしない（エージェント ID が無効になる #92）\n"
        "     再発行のときは既存インスタンスを作り直す（旧インスタンスは旧 blueprint を持ち続ける）\n"
        "  3. python scripts/setup_autopilot_instance.py --env <.env> "
        "--hired-user-id <autopilot-approval.json の hiredUserId> --execute で"
        "採用後の設定（スコープ・Dataverse・評価Hub・写真）\n"
        "  4. python scripts/run_regression_tests.py --check / --execute で回帰テスト\n"
        "  詳細: references/foundry-autopilot.md §6"
    )
    print("  Type=Agent template と採用可能であることを確認するまで、デプロイ完了とは報告しないでください。")
    if schedules_enabled():
        print("  定期実行: python scripts/provision_schedule_trigger.py --execute でタイマー（Logic App）を作成")
    if mail_invocations_enabled():
        print(
            "  メール受信: python scripts/provision_mail_trigger.py で plan → prepare "
            "→ enable の順にLogic Appを作成"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
