#!/usr/bin/env python3
"""Safely deploy an App Service ZIP without blindly retrying an unknown outcome.

Normal flow:
  1. ``plan`` validates the Azure target and ZIP hash, then writes PLAN_HASH.
  2. ``apply`` verifies that hash and submits one asynchronous deployment.
  3. A CLI timeout / 502 is not retried. The script reads deployment history and
     adopts the newly accepted deployment, otherwise records an ambiguous state.
  4. ``resume`` polls the recorded deployment and performs health/read-back checks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


PLAN_VERSION = "2026-12"
SUCCESS_STATUS = 4


class DeploymentError(RuntimeError):
    pass


class AmbiguousDeploymentError(DeploymentError):
    pass


def _az_executable() -> str:
    executable = shutil.which("az")
    if not executable:
        raise DeploymentError("Azure CLI (az) was not found in PATH.")
    return executable


def run_command(
    command: list[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and completed.returncode:
        detail = (completed.stderr or completed.stdout).strip()
        raise DeploymentError(detail or f"Command failed: {' '.join(command[:4])}")
    return completed


def az_json(arguments: list[str]) -> Any:
    result = run_command(
        [_az_executable(), *arguments, "--output", "json", "--only-show-errors"]
    )
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def active_account() -> dict[str, Any]:
    value = az_json(["account", "show"])
    if not isinstance(value, dict):
        raise DeploymentError("Azure CLI does not have an active account.")
    return value


def ensure_target(plan: dict[str, Any]) -> None:
    account = active_account()
    expected = plan["target"]
    if str(account.get("tenantId") or "").casefold() != str(expected["tenantId"]).casefold():
        raise DeploymentError(
            "Azure CLI active tenant differs from the approved target tenant. "
            "Resolve and select the same-tenant subscription first."
        )
    if str(account.get("id") or "").casefold() != str(expected["subscriptionId"]).casefold():
        raise DeploymentError(
            "Azure CLI active subscription differs from the approved subscription. "
            "Resolve and select the approved subscription first."
        )


def webapp_exists(resource_group: str, app_name: str) -> dict[str, Any]:
    value = az_json(
        ["webapp", "show", "--resource-group", resource_group, "--name", app_name]
    )
    if not isinstance(value, dict) or not value.get("id"):
        raise DeploymentError("The target App Service could not be read back.")
    return value


def deployments(resource_group: str, app_name: str) -> list[dict[str, Any]]:
    value = az_json(
        [
            "webapp",
            "log",
            "deployment",
            "list",
            "--resource-group",
            resource_group,
            "--name",
            app_name,
        ]
    )
    if not isinstance(value, list):
        raise DeploymentError("App Service deployment history did not return a list.")
    return [
        row
        for row in value
        if not str(row.get("id") or "").startswith("temp-")
    ]


def in_progress(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("complete") is False]


def new_deployments(
    rows: list[dict[str, Any]],
    known_ids: set[str],
) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row.get("id")
        and not str(row.get("id")).startswith("temp-")
        and str(row.get("id")) not in known_ids
    ]


def submit_once_or_adopt(
    *,
    known_ids: set[str],
    submit: Callable[[], Any],
    read: Callable[[], list[dict[str, Any]]],
    read_attempts: int = 1,
    read_interval: int = 0,
) -> dict[str, Any]:
    """Submit exactly once; on an unknown CLI result, adopt only an observed deployment."""
    upload_error: BaseException | None = None
    try:
        submit()
    except BaseException as error:  # The state is intentionally inspected before raising.
        upload_error = error
    for attempt in range(max(1, read_attempts)):
        rows = read()
        candidates = new_deployments(rows, known_ids)
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            pending = [row for row in candidates if not row.get("complete")]
            if len(pending) == 1:
                return pending[0]
            raise AmbiguousDeploymentError(
                "Multiple new deployments were observed; no automatic retry or guess is allowed."
            )
        if attempt + 1 < read_attempts and read_interval:
            time.sleep(read_interval)
    if upload_error is not None:
        raise AmbiguousDeploymentError(
            "App Service deploy returned an unknown result, but no new deployment "
            "ID was observed. Do not retry until deployment history or health is confirmed."
        ) from upload_error
    raise AmbiguousDeploymentError(
        "The deploy command returned, but no new deployment ID was observed."
    )


def http_status(url: str, method: str = "GET") -> int:
    data = b"{}" if method.upper() in {"POST", "PUT", "PATCH"} else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def build_plan(args: argparse.Namespace) -> dict[str, Any]:
    zip_path = Path(args.zip)
    if not zip_path.is_file():
        raise DeploymentError(f"ZIP artifact was not found: {zip_path}")
    if not zipfile.is_zipfile(zip_path):
        raise DeploymentError(f"Artifact is not a valid ZIP: {zip_path}")
    target = {
        "tenantId": args.tenant_id,
        "subscriptionId": args.subscription_id,
    }
    plan: dict[str, Any] = {
        "version": PLAN_VERSION,
        "operation": "deploy-app-service-zip",
        "target": target,
        "resourceGroup": args.resource_group,
        "appName": args.app_name,
        "artifact": {
            "path": str(zip_path.resolve()),
            "sha256": file_hash(zip_path),
        },
        "verification": {
            "healthPath": args.health_path,
            "healthStatus": args.health_status,
            "protectedPath": args.protected_path,
            "protectedMethod": args.protected_method,
            "protectedStatus": args.protected_status,
        },
    }
    plan["planHash"] = canonical_hash(plan)
    ensure_target(plan)
    app = webapp_exists(args.resource_group, args.app_name)
    plan["observedApp"] = {
        "id": app["id"],
        "state": app.get("state"),
        "httpsOnly": app.get("httpsOnly"),
    }
    # Recompute after the read-back so the approved plan includes the concrete target.
    plan["planHash"] = canonical_hash({k: v for k, v in plan.items() if k != "planHash"})
    atomic_json(Path(args.out), plan)
    return plan


def load_plan(path: Path, expected_hash: str) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    digest = canonical_hash({k: v for k, v in plan.items() if k != "planHash"})
    if digest != plan.get("planHash") or digest != expected_hash:
        raise DeploymentError("The approved plan hash no longer matches the plan.")
    return plan


def state_path_for(plan_path: Path, explicit: Path | None) -> Path:
    return explicit or plan_path.with_suffix(plan_path.suffix + ".state.json")


def load_state(path: Path, plan_hash: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("planHash") != plan_hash:
        raise DeploymentError(
            "The state file belongs to another plan. Use a new state file; do not overwrite it."
        )
    return state


def poll_deployment(
    plan: dict[str, Any],
    deployment_id: str,
    state_file: Path,
    state: dict[str, Any],
    *,
    timeout: int,
    interval: int,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        rows = deployments(plan["resourceGroup"], plan["appName"])
        match = next((row for row in rows if row.get("id") == deployment_id), None)
        state["lastReadBack"] = utc_now()
        state["deployment"] = match
        atomic_json(state_file, state)
        if not match:
            raise DeploymentError(
                f"Deployment {deployment_id} is not present in the read-back history."
            )
        if match.get("complete") is True:
            if str(match.get("status")) != str(SUCCESS_STATUS):
                state["phase"] = "failed"
                atomic_json(state_file, state)
                raise DeploymentError(
                    f"Deployment {deployment_id} completed with status {match.get('status')}."
                )
            state["phase"] = "deployed"
            atomic_json(state_file, state)
            return match
        if time.monotonic() >= deadline:
            state["phase"] = "readback-timeout"
            atomic_json(state_file, state)
            raise DeploymentError(
                "Deployment read-back timed out. Run resume; the ZIP was not resent."
            )
        time.sleep(interval)


def verification(plan: dict[str, Any]) -> dict[str, Any]:
    base = f"https://{plan['appName']}.azurewebsites.net"
    checks = plan["verification"]
    result = {
        "healthStatus": http_status(f"{base}{checks['healthPath']}", "GET"),
    }
    if checks.get("protectedPath"):
        result["protectedStatus"] = http_status(
            f"{base}{checks['protectedPath']}",
            checks.get("protectedMethod") or "POST",
        )
    expected_health = int(checks["healthStatus"])
    if result["healthStatus"] != expected_health:
        raise DeploymentError(
            f"Health check returned {result['healthStatus']}; expected {expected_health}."
        )
    if checks.get("protectedPath"):
        expected_protected = int(checks["protectedStatus"])
        if result["protectedStatus"] != expected_protected:
            raise DeploymentError(
                f"Protected check returned {result['protectedStatus']}; "
                f"expected {expected_protected}."
            )
    return result


def apply_plan(
    plan_path: Path,
    expected_hash: str,
    state_file: Path,
    *,
    resume_only: bool,
    timeout: int,
    interval: int,
) -> dict[str, Any]:
    plan = load_plan(plan_path, expected_hash)
    artifact = Path(plan["artifact"]["path"])
    if file_hash(artifact) != plan["artifact"]["sha256"]:
        raise DeploymentError("The ZIP artifact changed after the plan was approved.")
    ensure_target(plan)
    webapp_exists(plan["resourceGroup"], plan["appName"])

    state = load_state(state_file, expected_hash)
    if state and state.get("phase") == "completed":
        return state["result"]
    if state and state.get("deploymentId"):
        deployment_id = state["deploymentId"]
        poll_deployment(plan, deployment_id, state_file, state, timeout=timeout, interval=interval)
        checks = verification(plan)
        state.update(
            {
                "phase": "completed",
                "completedAt": utc_now(),
                "result": {"deploymentId": deployment_id, **checks},
            }
        )
        atomic_json(state_file, state)
        return state["result"]

    before = deployments(plan["resourceGroup"], plan["appName"])
    if state:
        known_from_state = set(state.get("knownDeploymentIds") or [])
        candidates = new_deployments(before, known_from_state)
        if len(candidates) == 1:
            state["deploymentId"] = candidates[0].get("id")
            state["phase"] = "read-back"
            atomic_json(state_file, state)
            deployment_id = str(state["deploymentId"])
            poll_deployment(
                plan,
                deployment_id,
                state_file,
                state,
                timeout=timeout,
                interval=interval,
            )
            checks = verification(plan)
            state.update(
                {
                    "phase": "completed",
                    "completedAt": utc_now(),
                    "result": {"deploymentId": deployment_id, **checks},
                }
            )
            atomic_json(state_file, state)
            return state["result"]
        if len(candidates) > 1:
            raise AmbiguousDeploymentError(
                "Multiple new deployments appeared after the upload started; "
                "the script did not choose one or resend the ZIP."
            )
        raise AmbiguousDeploymentError(
            "A previous upload was recorded but no deployment ID can be read back. "
            "The ZIP is not resent."
        )

    known_ids = {str(row.get("id") or "") for row in before}
    active = in_progress(before)
    if active:
        ids = ", ".join(str(row.get("id")) for row in active)
        raise AmbiguousDeploymentError(
            "An App Service deployment is already running, so this plan did not upload. "
            f"Inspect {ids} and resume it only when the accepted artifact is known."
        )
    elif resume_only:
        raise AmbiguousDeploymentError(
            "Resume was requested, but no recorded or in-progress deployment could be found."
        )
    else:
        state = {
            "planHash": expected_hash,
            "phase": "upload-started",
            "knownDeploymentIds": sorted(known_ids),
            "createdAt": utc_now(),
        }
        atomic_json(state_file, state)

        def submit() -> None:
            result = run_command(
                [
                    _az_executable(),
                    "webapp",
                    "deploy",
                    "--resource-group",
                    plan["resourceGroup"],
                    "--name",
                    plan["appName"],
                    "--src-path",
                    plan["artifact"]["path"],
                    "--type",
                    "zip",
                    "--async",
                    "true",
                    "--clean",
                    "true",
                    "--restart",
                    "true",
                    "--only-show-errors",
                ],
                check=False,
            )
            if result.returncode:
                raise DeploymentError(
                    (result.stderr or result.stdout).strip()
                    or f"az webapp deploy exited {result.returncode}"
                )

        try:
            deployment = submit_once_or_adopt(
                known_ids=known_ids,
                submit=submit,
                read=lambda: deployments(plan["resourceGroup"], plan["appName"]),
                read_attempts=12,
                read_interval=min(interval, 5),
            )
        except AmbiguousDeploymentError:
            state["phase"] = "ambiguous"
            state["lastReadBack"] = utc_now()
            atomic_json(state_file, state)
            raise
        state.update(
            {
                "phase": "read-back",
                "deploymentId": deployment.get("id"),
                "deploymentAcceptedAt": utc_now(),
            }
        )
        atomic_json(state_file, state)

    deployment_id = str(state["deploymentId"])
    deployed = poll_deployment(
        plan,
        deployment_id,
        state_file,
        state,
        timeout=timeout,
        interval=interval,
    )
    checks = verification(plan)
    result = {
        "deploymentId": deployed.get("id"),
        **checks,
    }
    state.update(
        {
            "phase": "completed",
            "completedAt": utc_now(),
            "result": result,
        }
    )
    atomic_json(state_file, state)
    return result


def parser() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(description=__doc__)
    subcommands = parent.add_subparsers(dest="command", required=True)

    plan = subcommands.add_parser("plan", help="Validate target and produce a deploy plan.")
    plan.add_argument("--tenant-id", default=os.getenv("AZURE_TENANT_ID") or os.getenv("TENANT_ID"))
    plan.add_argument("--subscription-id", default=os.getenv("AZURE_SUBSCRIPTION_ID"))
    plan.add_argument("--resource-group", default=os.getenv("AZURE_RESOURCE_GROUP"), required=False)
    plan.add_argument("--app-name", default=os.getenv("AZURE_APP_SERVICE_NAME"), required=False)
    plan.add_argument("--zip", default=os.getenv("AZURE_APP_SERVICE_ZIP"), required=False)
    plan.add_argument("--health-path", default="/healthz")
    plan.add_argument("--health-status", type=int, default=200)
    plan.add_argument("--protected-path", default="")
    plan.add_argument("--protected-method", choices=("GET", "POST"), default="POST")
    plan.add_argument("--protected-status", type=int, default=401)
    plan.add_argument("--out", required=True)

    for name in ("apply", "resume"):
        command = subcommands.add_parser(name, help=f"{name.title()} an approved deployment.")
        command.add_argument("--plan", required=True, type=Path)
        command.add_argument("--expected-hash", required=True)
        command.add_argument("--state-file", type=Path)
        command.add_argument("--timeout", type=int, default=600)
        command.add_argument("--interval", type=int, default=10)
    return parent


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command == "plan":
            for key, value in (
                ("--tenant-id", args.tenant_id),
                ("--subscription-id", args.subscription_id),
                ("--resource-group", args.resource_group),
                ("--app-name", args.app_name),
                ("--zip", args.zip),
            ):
                if not value:
                    raise DeploymentError(f"{key} is required.")
            plan_value = build_plan(args)
            print(json.dumps(plan_value, ensure_ascii=False, indent=2))
            print(f"PLAN_HASH={plan_value['planHash']}")
            return 0
        plan_path = args.plan.resolve()
        state = args.state_file or plan_path.with_suffix(plan_path.suffix + ".state.json")
        result = apply_plan(
            plan_path,
            args.expected_hash,
            state.resolve(),
            resume_only=args.command == "resume",
            timeout=args.timeout,
            interval=args.interval,
        )
        print(json.dumps({"status": "ok", **result}, ensure_ascii=False, indent=2))
        return 0
    except (DeploymentError, OSError, json.JSONDecodeError, zipfile.BadZipFile) as error:
        print(
            json.dumps({"status": "failed", "error": str(error)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
