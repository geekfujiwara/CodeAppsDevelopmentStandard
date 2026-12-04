#!/usr/bin/env python3
"""Grant resource *delegated* scopes to the Agent 365 agent instance.

The normal Work IQ route requests ``WorkIQAgent.Ask`` / ``WorkIQ.Read`` /
``WorkIQ.Act`` with ``--principal-id`` bound to the hired agent user.
``Principal`` consent is the standard; tenant-wide Work IQ consent is not the
default.

Use this when a capability is not reachable through the Work IQ MCP server.
Work IQ enforces its own Rego path allowlist on top of Entra consent, and
``/chats`` is not on it, so Teams chat creation and posting have to go straight
to Graph with a delegated token for the agent itself::

    User.Read Chat.Create Chat.Read ChatMessage.Send

Application (app-only) permissions are not an alternative: app-only chat
posting requires ``Teamwork.Migrate.All`` (a protected API) and the message
would not appear as coming from the agent.

Other capabilities need extra delegated scopes on the same grant:

* ``Mail.Send`` -- replying to mail as HTML via ``POST /me/messages/{id}/reply``.
  Work IQ's reply action only carries a plain-text comment, which kills links,
  so the reply is sent through Graph instead. ``Mail.ReadWrite`` is not enough.
* ``Files.ReadWrite`` -- listing and sharing files the agent produced (B14).
* ``Files.Read.All`` -- reading a file someone attached from OneDrive, which
  arrives as a sharing link only (B16, ``/shares/{id}/driveItem/content``).

Pass them together with the defaults, for example::

    --scopes "User.Read Chat.Create Chat.Read ChatMessage.Send Mail.Send Files.ReadWrite"

The grant is per *instance*, exactly like grant_agent_instance_consent.py, so
it has to be repeated whenever the agent instance is recreated. An existing
grant for the same (client, resource) pair is merged rather than replaced --
Entra allows only one row per pair, and POSTing a second one fails.

Requires Microsoft Graph ``DelegatedPermissionGrant.ReadWrite.All`` (or an
administrator role such as Privileged Role Administrator / Global
Administrator). Uses the shared ``auth_helper`` cache; it does not run ``az login``.

Usage:
    python scripts/grant_agent_graph_scopes.py --instance-id <guid>
    python scripts/grant_agent_graph_scopes.py --instance-name "Contoso Agent A" \
        --scopes "User.Read Chat.Create Chat.Read ChatMessage.Send"
    python scripts/grant_agent_graph_scopes.py --instance-id <guid> --check
    python scripts/grant_agent_graph_scopes.py --resource-app-id <WORK_IQ_APP_ID> \
        --scopes "WorkIQAgent.Ask WorkIQ.Read WorkIQ.Act" --principal-id <agent-user-object-id>
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from requests import RequestException, Session

# Microsoft Graph. Same appId in every tenant; the objectId differs per tenant.
GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
WORK_IQ_APP_ID = "fdcc1f02-fc51-4226-8753-f668596af7f7"
GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
# Enough to create a chat and post into it as the agent itself.
DEFAULT_SCOPES = "User.Read Chat.Create Chat.Read ChatMessage.Send"


def load_env(path: Path) -> None:
    """Load KEY=VALUE pairs from a .env file without overriding real env vars."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def graph_collection(graph: Session, path: str, **params: str) -> list[dict]:
    url = f"{GRAPH}{path}"
    rows = []
    while url:
        if not url.startswith(GRAPH + "/"):
            raise RuntimeError("Graph returned an unexpected continuation URL.")
        response = graph.get(url, params=params, timeout=60)
        response.raise_for_status()
        body = response.json()
        rows.extend(body["value"])
        url = body.get("@odata.nextLink", "")
        params = {}
    return rows


def service_principals(graph: Session, field: str, value: str, select: str) -> list[dict]:
    escaped = value.replace("'", "''")
    return graph_collection(graph, "/servicePrincipals", **{
        "$filter": f"{field} eq '{escaped}'", "$select": select,
    })


def resolve_instance_sp(graph: Session, instance_id: str | None, instance_name: str | None) -> dict:
    """Find the service principal of the agent instance (agentic user)."""
    sps = service_principals(graph, "appId" if instance_id else "displayName",
                             instance_id or instance_name or "", "id,appId,displayName,accountEnabled")
    if not sps:
        raise SystemExit(
            "Agent instance service principal not found. Create the instance in the "
            "Microsoft 365 admin center first, then retry."
        )
    if len(sps) > 1:
        listing = "\n".join(f"  {s['appId']}  {s['displayName']}" for s in sps)
        raise SystemExit(f"Multiple matches; rerun with --instance-id:\n{listing}")
    if sps[0].get("accountEnabled") is not True:
        raise RuntimeError("The selected instance service principal is not enabled.")
    return sps[0]


def assert_scopes_published(resource: dict, wanted: list[str]) -> None:
    """Fail before writing if a scope is not published by Graph as a delegated
    permission. A typo is otherwise accepted by the grant API and only shows up
    later as a silent 403 at runtime."""
    published = {s["value"] for s in resource["oauth2PermissionScopes"] if s["isEnabled"]}
    unknown = [s for s in wanted if s not in published]
    if unknown:
        raise SystemExit(
            "Not delegated permissions published by Microsoft Graph: "
            + ", ".join(unknown)
            + "\nCheck the spelling; application (app-only) roles cannot be granted here."
        )


def resource_grant(
    graph: Session, client_id: str, resource_id: str, principal_id: str | None = None
) -> dict | None:
    grants = graph_collection(graph, f"/servicePrincipals/{client_id}/oauth2PermissionGrants")
    consent_type = "Principal" if principal_id else "AllPrincipals"
    matches = [g for g in grants if g["resourceId"] == resource_id
               and g["consentType"] == consent_type
               and (not principal_id or g.get("principalId") == principal_id)]
    if len(matches) > 1:
        raise RuntimeError("Multiple matching delegated grants for this resource and principal. No changes were made.")
    return matches[0] if matches else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--instance-id", help="Agent instance appId (GUID). Defaults to $A365_AGENT_INSTANCE_ID.")
    group.add_argument("--instance-name", help="Agent instance display name, e.g. 'Contoso Agent A'.")
    parser.add_argument("--scopes", default=DEFAULT_SCOPES,
                        help=f"Space-separated delegated Graph scopes. Default: '{DEFAULT_SCOPES}'.")
    parser.add_argument(
        "--resource-app-id", default=GRAPH_APP_ID,
        help="Resource appId. Default Microsoft Graph; Dataverse is 00000007-0000-0000-c000-000000000000.",
    )
    parser.add_argument(
        "--principal-id",
        help="Restrict the delegated grant to this one user/agent object ID instead of all principals.",
    )
    parser.add_argument("--check", action="store_true", help="Only report the current grant state.")
    parser.add_argument("--env", default=".env")
    args = parser.parse_args()

    load_env(Path(args.env))
    instance_id = args.instance_id or (
        None if args.instance_name else
        os.environ.get("A365_AGENT_INSTANCE_ID") or os.environ.get("AGENT_INSTANCE_APP_ID")
    )
    if not instance_id and not args.instance_name:
        parser.error("--instance-id or --instance-name is required (or set A365_AGENT_INSTANCE_ID).")

    wanted = sorted({s for s in args.scopes.split() if s})
    if not wanted:
        parser.error("--scopes must list at least one delegated permission.")
    principal_id = args.principal_id
    if not principal_id and args.resource_app_id == WORK_IQ_APP_ID:
        principal_id = os.environ.get("AGENTIC_USER_ID", "").strip() or None
        if not principal_id:
            parser.error("--principal-id is required for Work IQ, or set AGENTIC_USER_ID in .env.")
    if principal_id and not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", principal_id
    ):
        parser.error("--principal-id must be an Entra object ID (GUID).")

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "standard" / "scripts"))
    from auth_helper import get_session

    try:
        with get_session(GRAPH_SCOPE) as graph:
            instance = resolve_instance_sp(graph, instance_id, args.instance_name)
            resources = service_principals(graph, "appId", args.resource_app_id,
                                           "id,displayName,oauth2PermissionScopes")
            if len(resources) != 1:
                raise RuntimeError("Could not uniquely resolve the resource service principal.")
            resource = resources[0]
            assert_scopes_published(resource, wanted)
            client_id, resource_id = instance["id"], resource["id"]
            print(f"instance : {instance['displayName']} ({instance['appId']})")
            print(f"resource : {resource['displayName']} ({args.resource_app_id})")
            print(f"scopes   : {' '.join(wanted)}")
            print("consent  : Principal (agent user only)" if principal_id else "consent  : AllPrincipals")

            existing = resource_grant(graph, client_id, resource_id, principal_id)
            current = set(existing["scope"].split()) if existing else set()
            missing = set(wanted) - current
            if not missing:
                print(f"OK: all requested scopes already granted ({existing['consentType']}).")
                return 0
            if args.check:
                print(f"MISSING: {' '.join(sorted(missing))}. Rerun without --check to grant them.")
                return 1

            merged = " ".join(sorted(current | missing))
            if existing:
                response = graph.patch(f"{GRAPH}/oauth2PermissionGrants/{existing['id']}",
                                       json={"scope": merged}, timeout=60)
            else:
                response = graph.post(f"{GRAPH}/oauth2PermissionGrants", json={
                    "clientId": client_id,
                    "consentType": "Principal" if principal_id else "AllPrincipals",
                    **({"principalId": principal_id} if principal_id else {}),
                    "resourceId": resource_id, "scope": merged,
                }, timeout=60)
            response.raise_for_status()
            for attempt in range(4):
                grant = resource_grant(graph, client_id, resource_id, principal_id)
                if grant and set(merged.split()) <= set(grant["scope"].split()):
                    print(f"Verified grant ({grant['consentType']}): {merged}")
                    return 0
                if attempt < 3:
                    time.sleep(2)
            raise RuntimeError("Graph did not return the expected consent after the write.")
    except (RuntimeError, RequestException, SystemExit) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
