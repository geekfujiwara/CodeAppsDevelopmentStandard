#!/usr/bin/env python3
"""Prepare an early administrator handoff and a per-tool review. Never change tenant policy."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


TOOL_REVIEW = {
    "ask": ("read", "Ask about a synthetic document; verify its canary and citations."),
    "call_function": ("read", "Discover a supported read-only function, then verify its exact result."),
    "create_entity": ("create", "Create one synthetic agent-owned event; read back ID, organizer and attendees."),
    "delete_entity": ("delete", "Delete only that fixture by ID; verify absence and recipient cancellation."),
    "discover": ("read", "Discover the event schema; verify the requested entity is returned."),
    "do_action": ("action", "Read both approved participants' getSchedule; compare complete free/busy."),
    "fetch": ("read", "Read /me and the exact fixture; verify the hired agent ID and fixture canary."),
    "fetch_blob": ("read", "Read one synthetic file; verify SHA-256 without exposing its content."),
    "get_schema": ("read", "Read the discovered event schema and required property types."),
    "list_agents": ("read", "List permitted agents; do not use this as an employee directory."),
    "retrieve": ("read", "Retrieve an exact synthetic search hit; verify its canary and source."),
    "search_paths": ("read", "Find a uniquely named synthetic fixture within approved paths."),
    "update_entity": ("update", "Update only the fixture by ID; verify the changed and preserved fields."),
}


def prepare_handoff(target: Path) -> Path:
    """Run before infrastructure provisioning so an admin can save changes while deployment proceeds."""
    path = target / ".mcp" / "work-iq-readiness.json"
    ignore = target / ".gitignore"
    content = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    entries = [".mcp/work-iq-readiness.json", ".mcp/meeting-manual-e2e.json"]
    missing = [entry for entry in entries if entry not in content.splitlines()]
    if missing:
        ignore.write_text(content.rstrip("\n") + "\n" + "\n".join(missing) + "\n", encoding="utf-8")
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing.get("schemaVersion") != 1 or existing.get("kind") != "work-iq-readiness":
            raise ValueError("Unrecognized Work IQ readiness file; review it instead of overwriting.")
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schemaVersion": 1,
        "kind": "work-iq-readiness",
        "preparedAt": datetime.now(timezone.utc).isoformat(),
        "status": "administrator-action-required",
        "administratorRole": "AI Administrator",
        "roleEvidence": "https://learn.microsoft.com/microsoft-agent-365/admin/manage-plugins-skills-mcp-servers",
        "policyEvidence": "https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/policy-governance-mcp",
        "scope": "Tenant-wide; review impact and approve the exact changes separately.",
        "steps": [
            "Confirm the operator's currently active role and target tenant; eligible PIM membership is not activation.",
            "Review Agents > Tools > Work IQ MCP: availability, tools, tenant default and trusted-platform policy.",
            "Approve only required paths and operations; calendar creation needs writes and create.",
            "Save approved changes early; read back saved values and record the actual UTC save time locally.",
            "Continue scaffold/deployment independently. Propagation may take up to 24 hours, not a guaranteed delay.",
            "After hire/consent, measure each operation as the hired agent using Teams, Hub and runtime-version evidence.",
        ],
        "savedAt": None,
        "savedValuesVerified": False,
        "runtimeVerified": False,
        "tools": [
            {"tool": tool, "operation": operation, "check": check, "status": "unmeasured",
             "runtimeVersion": None, "hubTurn": None, "readBack": None}
            for tool, (operation, check) in TOOL_REVIEW.items()
        ],
        "guardrails": [
            "This is a handoff, not proof of permission, policy application, or a successful tool call.",
            "No guessed private API. Observe the current portal contract before plan/hash approval/apply/read-back.",
            "Never turn a policy denial into automatic retries or Graph/other-identity fallback.",
            "CRUD uses disposable fixtures only. Do not delete unknown or pre-existing business data.",
            "A review row is passed only with successful tool completion, hired identity, version and read-back.",
            "Unavailable/unsupported tools remain unmeasured or blocked; do not treat them as passed.",
        ],
    }
    with path.open("x", encoding="utf-8") as output:
        output.write(json.dumps(body, ensure_ascii=False, indent=2) + "\n")
    return path
