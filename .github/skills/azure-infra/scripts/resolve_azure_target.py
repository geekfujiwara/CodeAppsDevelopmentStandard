#!/usr/bin/env python3
"""Resolve the approved Azure tenant and subscription before any resource write.

The resolver is read-only unless --select is passed. If the target tenant is not in
the Azure CLI cache, --authenticate performs a browser login. On Windows it
temporarily disables WAM so Azure CLI opens the operating system's default browser,
then restores the previous broker setting.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any


class TargetResolutionError(RuntimeError):
    pass


def _az_executable() -> str:
    executable = shutil.which("az")
    if not executable:
        raise TargetResolutionError("Azure CLI (az) was not found in PATH.")
    return executable


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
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
        raise TargetResolutionError(detail or f"Command failed: {' '.join(command[:3])}")
    return completed


def _az_json(arguments: list[str]) -> Any:
    result = _run([_az_executable(), *arguments, "--output", "json", "--only-show-errors"])
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)


def list_subscriptions() -> list[dict[str, Any]]:
    value = _az_json(["account", "list", "--all"])
    return value if isinstance(value, list) else []


def active_account() -> dict[str, Any] | None:
    result = _run(
        [
            _az_executable(),
            "account",
            "show",
            "--output",
            "json",
            "--only-show-errors",
        ],
        check=False,
    )
    if result.returncode or not result.stdout.strip():
        return None
    value = json.loads(result.stdout)
    return value if isinstance(value, dict) else None


def _config_broker_setting() -> str | None:
    result = _run(
        [
            _az_executable(),
            "config",
            "get",
            "core.enable_broker_on_windows",
            "--output",
            "json",
            "--only-show-errors",
        ],
        check=False,
    )
    if result.returncode or not result.stdout.strip():
        return None
    try:
        rows = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    if isinstance(rows, dict):
        value = rows.get("value")
    elif isinstance(rows, list) and rows:
        value = rows[0].get("value")
    else:
        return None
    return str(value) if value is not None else None


def _set_broker_setting(value: str | None) -> None:
    if value is None:
        _run(
            [
                _az_executable(),
                "config",
                "unset",
                "core.enable_broker_on_windows",
                "--only-show-errors",
            ],
            check=True,
        )
        return
    _run(
        [
            _az_executable(),
            "config",
            "set",
            f"core.enable_broker_on_windows={value}",
            "--only-show-errors",
        ]
    )


def authenticate_target_tenant(tenant_id: str) -> list[dict[str, Any]]:
    """Authenticate in the OS default browser and restore CLI config afterwards."""
    previous = _config_broker_setting() if os.name == "nt" else None
    try:
        if os.name == "nt":
            _run(
                [
                    _az_executable(),
                    "config",
                    "set",
                    "core.enable_broker_on_windows=false",
                    "--only-show-errors",
                ]
            )
        _run(
            [
                _az_executable(),
                "login",
                "--tenant",
                tenant_id,
                "--allow-no-subscriptions",
                "--only-show-errors",
            ]
        )
        return list_subscriptions()
    finally:
        if os.name == "nt":
            _set_broker_setting(previous)


def choose_subscription(
    accounts: list[dict[str, Any]],
    tenant_id: str,
    subscription_id: str | None,
) -> dict[str, Any]:
    candidates = [
        row
        for row in accounts
        if str(row.get("tenantId") or "").casefold() == tenant_id.casefold()
        and str(row.get("state") or "").casefold() == "enabled"
    ]
    if not candidates:
        if subscription_id and any(
            str(row.get("id") or "").casefold() == subscription_id.casefold()
            for row in accounts
        ):
            raise TargetResolutionError(
                "The requested subscription belongs to another tenant; "
                "cross-tenant or implicit fallback selection is not allowed."
            )
        raise TargetResolutionError(
            "No enabled Azure subscription is cached for the target tenant. "
            "Use --authenticate to sign in with the default browser."
        )
    if subscription_id:
        matches = [
            row
            for row in candidates
            if str(row.get("id") or "").casefold() == subscription_id.casefold()
        ]
        if len(matches) != 1:
            raise TargetResolutionError(
                "The requested subscription is not an enabled subscription in the target tenant; "
                "cross-tenant or implicit fallback selection is not allowed."
            )
        return matches[0]
    if len(candidates) != 1:
        listed = ", ".join(str(row.get("id")) for row in candidates)
        raise TargetResolutionError(
            "Multiple enabled subscriptions exist for the target tenant. "
            f"Pass --subscription-id explicitly. Candidates: {listed}"
        )
    return candidates[0]


def tenant_is_cached(accounts: list[dict[str, Any]], tenant_id: str) -> bool:
    return any(
        str(row.get("tenantId") or "").casefold() == tenant_id.casefold()
        for row in accounts
    )


def select_subscription(subscription_id: str) -> dict[str, Any] | None:
    _run(
        [
            _az_executable(),
            "account",
            "set",
            "--subscription",
            subscription_id,
            "--only-show-errors",
        ]
    )
    return active_account()


def public_account(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "tenantId": row.get("tenantId"),
        "subscriptionId": row.get("id"),
        "subscriptionName": row.get("name"),
        "state": row.get("state"),
        "isDefault": bool(row.get("isDefault")),
    }


def resolve(
    *,
    tenant_id: str,
    subscription_id: str | None,
    authenticate: bool,
    select: bool,
) -> dict[str, Any]:
    accounts = list_subscriptions()
    try:
        chosen = choose_subscription(accounts, tenant_id, subscription_id)
    except TargetResolutionError:
        if not authenticate or tenant_is_cached(accounts, tenant_id):
            raise
        accounts = authenticate_target_tenant(tenant_id)
        chosen = choose_subscription(accounts, tenant_id, subscription_id)

    active = active_account()
    active_before = public_account(active) if active else None
    if select:
        active = select_subscription(str(chosen["id"]))
    active_matches = bool(active) and (
        str(active.get("tenantId") or "").casefold() == tenant_id.casefold()
        and str(active.get("id") or "").casefold()
        == str(chosen.get("id") or "").casefold()
    )
    if select and not active_matches:
        raise TargetResolutionError(
            "Azure CLI active subscription did not read back as the selected target."
        )
    result = {
        "status": "ok",
        "target": public_account(chosen),
        "activeBefore": active_before,
        "activeAfter": public_account(active) if active else None,
        "activeMatchesTarget": active_matches,
        "selectionApplied": select,
        "sameTenant": True,
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tenant-id",
        default=os.getenv("AZURE_TENANT_ID") or os.getenv("TENANT_ID"),
        help="Required target tenant. Defaults to AZURE_TENANT_ID or TENANT_ID.",
    )
    parser.add_argument(
        "--subscription-id",
        default=os.getenv("AZURE_SUBSCRIPTION_ID"),
        help="Approved subscription ID. Required when the tenant exposes multiple subscriptions.",
    )
    parser.add_argument(
        "--authenticate",
        action="store_true",
        help="If the tenant is not cached, open the OS default browser and sign in once.",
    )
    parser.add_argument(
        "--select",
        action="store_true",
        help="After the read-only check, set this subscription as the active Azure CLI account.",
    )
    args = parser.parse_args()
    if not args.tenant_id:
        parser.error("--tenant-id (or AZURE_TENANT_ID / TENANT_ID) is required")
    try:
        result = resolve(
            tenant_id=args.tenant_id,
            subscription_id=args.subscription_id,
            authenticate=args.authenticate,
            select=args.select,
        )
    except (TargetResolutionError, json.JSONDecodeError, OSError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
