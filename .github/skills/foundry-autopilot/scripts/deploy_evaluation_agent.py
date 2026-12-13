#!/usr/bin/env python3
"""Publish the separate Foundry-hosted Evaluation Agent and its standard schedule tick.

This is deliberately not an M365 Autopilot. The agent uses the existing container image and the
Microsoft Agents SDK Harness, exposes only the Invocations protocol, and processes Dataverse
evaluation jobs tagged ``evaluation-agent-v2``. No Teams app, agent user or custom connector is
created.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
SKILL_ROOT = HERE.parent.parent
STANDARD_SCRIPTS = SKILL_ROOT.parent / "standard" / "scripts"
sys.path.insert(0, str(STANDARD_SCRIPTS))
import auth_helper  # noqa: E402

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
ARM_SCOPE = "https://management.azure.com/.default"
ARM = "https://management.azure.com"
DEFAULT_API_VERSION = "2025-11-15-preview"
COGNITIVE_API_VERSION = "2024-10-01"
PROCESSOR = "evaluation-agent-v2"


class DeployError(RuntimeError):
    pass


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    values.update({key: value for key, value in os.environ.items() if value})
    return values


def require(env: dict[str, str], key: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise DeployError(f"{key} is required")
    return value


def write_env_value(path: Path, key: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    replacement = f"{key}={value}"
    for index, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[index] = replacement
            break
    else:
        lines.append(replacement)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def foundry_request(env: dict[str, str], method: str, path: str, body: dict | None = None) -> dict:
    with auth_helper.get_session(FOUNDRY_SCOPE) as session:
        response = session.request(
            method,
            f"{require(env, 'FOUNDRY_PROJECT_ENDPOINT').rstrip('/')}{path}",
            json=body,
            headers={"Accept": "application/json", "Foundry-Features": "DigitalWorker=V1Preview"},
            timeout=180,
        )
    if not response.ok:
        raise DeployError(
            f"Foundry {method} {path} failed: {response.status_code} {response.text[:2000]}"
        )
    return response.json() if response.content else {}


def body_for(env: dict[str, str], agent_name: str, image_tag: str) -> dict[str, Any]:
    model = (
        env.get("EVAL_ANALYSIS_MODEL_DEPLOYMENT", "")
        or env.get("EVALUATION_JUDGE_DEPLOYMENT", "")
    ).strip()
    if not model:
        raise DeployError(
            "EVAL_ANALYSIS_MODEL_DEPLOYMENT must reference a lightweight Foundry deployment."
        )
    image = (
        f"{require(env, 'ACR_LOGIN_SERVER').rstrip('/')}/"
        f"{require(env, 'AGENT_IMAGE_NAME')}:{image_tag}"
    )
    environment = {
        "EVALUATION_AGENT_MODE": "true",
        "PUBLISHER_PREFIX": require(env, "PUBLISHER_PREFIX"),
        "DATAVERSE_URL": require(env, "DATAVERSE_URL"),
        "EVAL_ANALYSIS_MODEL_DEPLOYMENT": model,
        "EVALUATION_STALE_MINUTES": env.get("EVALUATION_STALE_MINUTES", "20"),
        "EVALUATION_MAX_JOBS_PER_TICK": env.get("EVALUATION_MAX_JOBS_PER_TICK", "12"),
        "EVALUATION_MAX_ATTEMPTS": env.get("EVALUATION_MAX_ATTEMPTS", "3"),
    }
    if env.get("USAGE_WORKSPACE_ID"):
        environment["USAGE_WORKSPACE_ID"] = env["USAGE_WORKSPACE_ID"]
    return {
        "definition": {
            "kind": "hosted",
            "image": image,
            "cpu": env.get("EVALUATION_AGENT_CONTAINER_CPU", "2"),
            "memory": env.get("EVALUATION_AGENT_CONTAINER_MEMORY", "4Gi"),
            "container_protocol_versions": [{"protocol": "invocations", "version": "v1"}],
            "environment_variables": environment,
        },
        "metadata": {"enableVnextExperience": "true"},
        "description": (
            "Hosted Evaluation Agent v2. Processes Dataverse analysis jobs and is not published to Teams."
        ),
        "agent_endpoint": {
            "protocols": ["invocations"],
            "protocol_configuration": {"invocations": {}},
            "authorization_schemes": [{"type": "Entra"}],
        },
    }


def account_deployment_url(env: dict[str, str], deployment: str) -> str:
    return (
        f"{ARM}/subscriptions/{require(env, 'AZURE_SUBSCRIPTION_ID')}"
        f"/resourceGroups/{require(env, 'AZURE_RESOURCE_GROUP')}"
        f"/providers/Microsoft.CognitiveServices/accounts/{require(env, 'AZURE_AI_ACCOUNT')}"
        f"/deployments/{deployment}"
    )


def ensure_evaluation_model(env: dict[str, str], *, execute: bool) -> None:
    deployment = require(env, "EVAL_ANALYSIS_MODEL_DEPLOYMENT")
    expected_model = env.get("EVAL_ANALYSIS_MODEL_NAME", "gpt-4.1-mini").strip()
    expected_version = env.get("EVAL_ANALYSIS_MODEL_VERSION", "2025-04-14").strip()
    sku = env.get("EVAL_ANALYSIS_MODEL_SKU", "GlobalStandard").strip()
    capacity = int(env.get("EVAL_ANALYSIS_MODEL_CAPACITY", "10"))
    with auth_helper.get_session(ARM_SCOPE) as session:
        response = None
        for attempt in range(6):
            response = session.get(
                account_deployment_url(env, deployment),
                params={"api-version": COGNITIVE_API_VERSION},
                timeout=60,
            )
            if response.status_code < 500:
                break
            if attempt < 5:
                delay = 10 * (attempt + 1)
                print(f"  ARM model read-back returned {response.status_code}; retrying in {delay}s")
                time.sleep(delay)
        assert response is not None
        if response.status_code == 200:
            data = response.json()
            model = data.get("properties", {}).get("model") or {}
            if (
                model.get("name") != expected_model
                or str(model.get("version") or "") != expected_version
            ):
                raise DeployError(
                    "Existing evaluation deployment points to "
                    f"{model.get('name')} {model.get('version')}; expected "
                    f"{expected_model} {expected_version}."
                )
            print(f"OK lightweight evaluation deployment '{deployment}' is Succeeded/reused.")
            return
        if response.status_code != 404:
            raise DeployError(
                f"Evaluation model read-back failed: {response.status_code} {response.text[:800]}"
            )
        if not execute:
            print(
                f"PLANNED lightweight deployment '{deployment}' "
                f"({expected_model} {expected_version}, {sku}, capacity {capacity})."
            )
            return
        payload = {
            "sku": {"name": sku, "capacity": capacity},
            "properties": {
                "model": {
                    "format": "OpenAI",
                    "name": expected_model,
                    "version": expected_version,
                }
            },
        }
        created = session.put(
            account_deployment_url(env, deployment),
            params={"api-version": COGNITIVE_API_VERSION},
            json=payload,
            timeout=180,
        )
        if not created.ok:
            raise DeployError(
                f"Evaluation model deployment failed: {created.status_code} {created.text[:1200]}"
            )
        for attempt in range(40):
            current = session.get(
                account_deployment_url(env, deployment),
                params={"api-version": COGNITIVE_API_VERSION},
                timeout=60,
            )
            current.raise_for_status()
            state = current.json().get("properties", {}).get("provisioningState", "")
            print(f"  evaluation model status={state} ({attempt + 1}/40)")
            if state == "Succeeded":
                return
            if state == "Failed":
                raise DeployError("Evaluation model deployment failed.")
            time.sleep(15)
        raise DeployError("Evaluation model deployment did not become Succeeded in time.")


def latest_version(env: dict[str, str], agent_name: str, api_version: str) -> int | None:
    try:
        payload = foundry_request(
            env, "GET", f"/agents/{agent_name}/versions?api-version={api_version}"
        )
    except DeployError as exc:
        if "404" in str(exc):
            return None
        raise
    values = payload.get("value") if isinstance(payload.get("value"), list) else []
    versions = [int(item["version"]) for item in values if str(item.get("version", "")).isdigit()]
    return max(versions) if versions else None


def wait_active(
    env: dict[str, str], agent_name: str, version: str, api_version: str
) -> dict[str, Any]:
    for attempt in range(40):
        result = foundry_request(
            env,
            "GET",
            f"/agents/{agent_name}/versions/{version}?api-version={api_version}",
        )
        status = result.get("status", "")
        print(f"  status={status} ({attempt + 1}/40)")
        if status == "active":
            return result
        if status == "failed":
            raise DeployError(f"Evaluation Agent version failed: {json.dumps(result, ensure_ascii=False)}")
        time.sleep(15)
    raise DeployError("Evaluation Agent version did not become active in time.")


def recycle_evaluation_sessions(
    env: dict[str, str], agent_name: str, version: str
) -> None:
    listed = foundry_request(
        env,
        "GET",
        f"/agents/{agent_name}/endpoint/sessions?api-version=v1&limit=100",
    )
    sessions = listed.get("data") or listed.get("value") or []
    stale = [
        session
        for session in sessions
        if session.get("status") != "deleted"
        and str((session.get("version_indicator") or {}).get("agent_version")) != str(version)
    ]
    print(f"== Recycling {len(stale)} stale Evaluation Agent session(s) ==")
    for session in stale:
        foundry_request(
            env,
            "DELETE",
            f"/agents/{agent_name}/endpoint/sessions/{session['agent_session_id']}?api-version=v1",
        )
        print(f"  deleted {session['agent_session_id'][:12]}…")


def grant_foundry_role(env: dict[str, str], principal_id: str) -> None:
    scope = (
        f"/subscriptions/{require(env, 'AZURE_SUBSCRIPTION_ID')}"
        f"/resourceGroups/{require(env, 'AZURE_RESOURCE_GROUP')}"
        f"/providers/Microsoft.CognitiveServices/accounts/{require(env, 'AZURE_AI_ACCOUNT')}"
        f"/projects/{require(env, 'AZURE_AI_PROJECT')}"
    )
    with auth_helper.get_session(ARM_SCOPE) as session:
        definitions = session.get(
            f"{ARM}{scope}/providers/Microsoft.Authorization/roleDefinitions",
            params={
                "api-version": "2022-04-01",
                "$filter": "roleName eq 'Foundry User'",
            },
            timeout=60,
        )
        definitions.raise_for_status()
        found = definitions.json().get("value") or []
        if not found:
            raise DeployError("Foundry User role definition was not found.")
        body = {
            "properties": {
                "roleDefinitionId": found[0]["id"],
                "principalId": principal_id,
                "principalType": "ServicePrincipal",
            }
        }
        response = session.put(
            f"{ARM}{scope}/providers/Microsoft.Authorization/roleAssignments/{uuid.uuid4()}",
            params={"api-version": "2022-04-01"},
            json=body,
            timeout=60,
        )
    if response.status_code not in (200, 201) and "RoleAssignmentExists" not in response.text:
        raise DeployError(
            f"Foundry User role assignment failed: {response.status_code} {response.text[:800]}"
        )
    print("  OK Foundry User role is assigned to the Evaluation Agent identity.")


def run_child(command: list[str], cwd: Path, env: dict[str, str]) -> None:
    result = subprocess.run(
        command,
        cwd=cwd,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="" if result.stderr.endswith("\n") else "\n")
    if result.returncode != 0:
        raise DeployError(f"{Path(command[1]).name} failed with exit code {result.returncode}")


def check(
    env_path: Path, env: dict[str, str], agent_name: str, image_tag: str
) -> dict[str, Any]:
    ensure_evaluation_model(env, execute=False)
    body = body_for(env, agent_name, image_tag)
    result = subprocess.run(
        [
            sys.executable,
            str(SKILL_ROOT / "scripts" / "setup_evaluation_dataverse.py"),
            "--check",
            "--env",
            str(env_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={**os.environ, **env},
    )
    if result.returncode not in (0, 3):
        raise DeployError((result.stdout + result.stderr).strip())
    if result.returncode == 3:
        print("  Schema has planned additions; deploy will apply them first.")
    print(json.dumps(body, indent=2, ensure_ascii=False))
    print(f"OK Evaluation Agent preflight: {agent_name}, processor={PROCESSOR}.")
    return body


def deploy(
    env_path: Path,
    env: dict[str, str],
    agent_name: str,
    image_tag: str,
    *,
    provision_schedule: bool,
    recycle_sessions: bool = False,
) -> None:
    ensure_evaluation_model(env, execute=True)
    body = body_for(env, agent_name, image_tag)
    api_version = env.get("FOUNDRY_API_VERSION", DEFAULT_API_VERSION)
    project_root = env_path.parent

    run_child(
        [
            sys.executable,
            str(SKILL_ROOT / "scripts" / "setup_evaluation_dataverse.py"),
            "--env",
            str(env_path),
        ],
        project_root,
        env,
    )
    run_child(
        [
            sys.executable,
            str(SKILL_ROOT / "scripts" / "setup_evaluation_hub_user_role.py"),
            "--env",
            str(env_path),
        ],
        project_root,
        env,
    )
    run_child(
        [
            sys.executable,
            str(SKILL_ROOT / "scripts" / "setup_agent_dataverse_user.py"),
            "--env",
            str(env_path),
        ],
        project_root,
        env,
    )
    previous = latest_version(env, agent_name, api_version)
    created = foundry_request(
        env,
        "POST",
        f"/agents/{agent_name}/versions?api-version={api_version}",
        body,
    )
    version = str(created.get("version") or "")
    if not version:
        raise DeployError("Foundry did not return an Evaluation Agent version.")
    if previous is not None and int(version) <= previous:
        raise DeployError(
            "Foundry reused the previous version. Build and pass a new AGENT_IMAGE_TAG."
        )
    if created.get("status") != "active":
        created = wait_active(env, agent_name, version, api_version)
    foundry_request(
        env,
        "PATCH",
        f"/agents/{agent_name}?api-version={api_version}",
        {"agent_endpoint": body["agent_endpoint"]},
    )
    if recycle_sessions:
        recycle_evaluation_sessions(env, agent_name, version)
    else:
        print("Existing Evaluation Agent sessions preserved; verify the new version with a new session.")
    identity = created.get("instance_identity") or {}
    principal_id = str(identity.get("principal_id") or "")
    client_id = str(identity.get("client_id") or "")
    if not principal_id or not client_id:
        raise DeployError("Evaluation Agent instance identity was not returned by Foundry.")
    grant_foundry_role(env, principal_id)
    run_child(
        [
            sys.executable,
            str(SKILL_ROOT / "scripts" / "setup_agent_dataverse_user.py"),
            "--env",
            str(env_path),
            "--client-id",
            client_id,
            "--display-name",
            "Evaluation Agent v2",
        ],
        project_root,
        env,
    )
    write_env_value(env_path, "EVALUATION_AGENT_NAME", agent_name)
    write_env_value(env_path, "EVALUATION_AGENT_VERSION", version)
    write_env_value(env_path, "EVALUATION_AGENT_IDENTITY_CLIENT_ID", client_id)
    print(f"OK Evaluation Agent {agent_name} version {version} is active and read back.")
    if provision_schedule:
        run_child(
            [
                sys.executable,
                str(SKILL_ROOT / "scripts" / "provision_routine_trigger.py"),
                "--env",
                str(env_path),
                "--agent-name",
                agent_name,
                "--logic-app-name",
                env.get("EVALUATION_SCHEDULE_LOGIC_APP_NAME")
                or f"{agent_name}-schedule",
                "--execute",
            ],
            project_root,
            env,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--agent-name")
    parser.add_argument("--image-tag")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--skip-schedule", action="store_true")
    parser.add_argument("--recycle-sessions", action="store_true",
                        help="Explicitly remove old evaluation sessions after confirming no job is running.")
    args = parser.parse_args()
    if args.execute == args.check:
        parser.error("specify exactly one of --check or --execute")

    env = load_env(args.env)
    agent_name = (
        args.agent_name
        or env.get("EVALUATION_AGENT_NAME")
        or f"{require(env, 'AGENT_NAME')}-evaluation"
    )
    env.setdefault("EVAL_ANALYSIS_MODEL_DEPLOYMENT", f"{agent_name}-judge")
    image_tag = args.image_tag or env.get("AGENT_IMAGE_TAG", "").strip()
    if not image_tag:
        raise SystemExit("--image-tag or AGENT_IMAGE_TAG is required")
    try:
        from check_copilot_harness import require_project

        require_project(args.env.resolve().parent)
        if args.check:
            check(args.env, env, agent_name, image_tag)
        else:
            deploy(
                args.env,
                env,
                agent_name,
                image_tag,
                provision_schedule=not args.skip_schedule,
                recycle_sessions=args.recycle_sessions,
            )
    except (DeployError, OSError, ValueError, SyntaxError) as exc:
        print(f"NG: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
