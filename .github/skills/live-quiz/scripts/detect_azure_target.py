"""Read-only Azure target detection for live-quiz deployments."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass

Runner = Callable[..., subprocess.CompletedProcess[str]]


def run_json(arguments: list[str], *, az: str, runner: Runner = subprocess.run) -> object:
    completed = runner([az, *arguments, "--only-show-errors", "--output", "json"],
                       check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(f"Azure CLI query failed: {detail[:500]}")
    try:
        return json.loads(completed.stdout or "null")
    except json.JSONDecodeError as error:
        raise RuntimeError("Azure CLI returned invalid JSON.") from error


def resource_group_suggestion(slug: str, region: str) -> str:
    compact = re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,29})", compact):
        raise ValueError("APP_SLUG must be 1-30 lowercase letters, numbers, or hyphens.")
    region_hint = re.sub(r"[^a-z0-9-]+", "-", region.lower()).strip("-")
    candidate = f"rg-{compact}-{region_hint}-dev"
    if len(candidate) > 90:
        raise ValueError("The suggested resource group name is too long.")
    return candidate


def detect(
    *,
    az: str,
    slug: str,
    region: str,
    expected_account: str | None,
    expected_tenant: str | None,
    expected_subscription: str | None,
    resource_group: str | None,
    runner: Runner = subprocess.run,
) -> dict:
    account = run_json(["account", "show"], az=az, runner=runner)
    if not isinstance(account, dict):
        raise RuntimeError("Azure CLI did not return an active account.")
    selected = {
        "account": account.get("user", {}).get("name"),
        "accountType": account.get("user", {}).get("type"),
        "tenantId": account.get("tenantId"),
        "subscriptionId": account.get("id"),
        "subscriptionName": account.get("name"),
        "state": account.get("state"),
    }
    mismatches: list[str] = []
    if expected_account and selected["account"] and selected["account"].lower() != expected_account.lower():
        mismatches.append("account")
    if expected_tenant and selected["tenantId"] and selected["tenantId"].lower() != expected_tenant.lower():
        mismatches.append("tenant")
    if expected_subscription and selected["subscriptionId"] and selected["subscriptionId"].lower() != expected_subscription.lower():
        mismatches.append("subscription")
    if selected["accountType"] != "user":
        mismatches.append("accountType")
    if selected["state"] != "Enabled":
        mismatches.append("subscriptionState")

    subscriptions = run_json(["account", "list", "--all"], az=az, runner=runner)
    candidates = []
    if isinstance(subscriptions, list):
        for item in subscriptions:
            if item.get("state") == "Enabled" and item.get("tenantId") == selected["tenantId"]:
                candidates.append({
                    "id": item.get("id"), "name": item.get("name"), "tenantId": item.get("tenantId"),
                })
    groups: list[str] = []
    if not mismatches:
        listed = run_json(["group", "list"], az=az, runner=runner)
        if isinstance(listed, list):
            groups = [str(group.get("name")) for group in listed if group.get("name")]

    suggestion = resource_group_suggestion(slug, region)
    chosen = resource_group or suggestion
    return {
        "selected": selected,
        "selectionMatches": not mismatches,
        "mismatches": mismatches,
        "subscriptionCandidates": candidates,
        "resourceGroup": chosen,
        "suggestedResourceGroup": suggestion,
        "resourceGroupExists": chosen in groups,
        "resourceGroupNames": groups,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--az", default="az", help="Azure CLI executable")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--expected-account")
    parser.add_argument("--expected-tenant")
    parser.add_argument("--expected-subscription")
    parser.add_argument("--resource-group")
    parser.add_argument("--output", type=Path, help="Optional local plan fragment")
    args = parser.parse_args(argv)
    try:
        plan = detect(
            az=args.az,slug=args.slug,region=args.region,
            expected_account=args.expected_account,expected_tenant=args.expected_tenant,
            expected_subscription=args.expected_subscription,resource_group=args.resource_group,
        )
    except (RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    text = json.dumps(plan, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if plan["selectionMatches"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
