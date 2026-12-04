#!/usr/bin/env python3
"""Inspect the delegated Graph consent used by the Teams E2E client."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parents[1] / "standard" / "scripts"))
from scaffold_ai_teammate import load_dotenv  # noqa: E402
import auth_helper  # noqa: E402

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
REQUIRED_SCOPES = (
    "User.Read",
    "Chat.Create",
    "Chat.Read",
    "ChatMessage.Send",
    "Calendars.ReadBasic",
    "Files.ReadWrite",
    "Mail.ReadBasic",
    "Presence.Read.All",
)


def graph_get(session, path: str, **params: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    url = f"{GRAPH}{path}"
    while url:
        response = session.get(url, params=params, timeout=60)
        response.raise_for_status()
        body = response.json()
        rows.extend(body.get("value") or [])
        url = body.get("@odata.nextLink") or ""
        params = {}
    return rows


def assess_consent(
    *,
    permissions: list[dict[str, Any]],
    grants: list[dict[str, Any]],
    owner_id: str,
) -> dict[str, Any]:
    published = {
        str(item.get("value")): {
            "type": str(item.get("type") or ""),
            "enabled": item.get("isEnabled") is True,
        }
        for item in permissions
        if item.get("value")
    }
    all_principal: set[str] = set()
    owner_scopes: set[str] = set()
    for grant in grants:
        scopes = {
            item for item in str(grant.get("scope") or "").split()
            if item
        }
        if grant.get("consentType") == "AllPrincipals":
            all_principal |= scopes
        elif (
            grant.get("consentType") == "Principal"
            and str(grant.get("principalId") or "").casefold()
            == owner_id.casefold()
        ):
            owner_scopes |= scopes
    missing = sorted(set(REQUIRED_SCOPES) - owner_scopes)
    admin_required = sorted(
        scope
        for scope in REQUIRED_SCOPES
        if published.get(scope, {}).get("type") == "Admin"
    )
    unavailable = sorted(
        scope
        for scope in REQUIRED_SCOPES
        if not published.get(scope, {}).get("enabled")
    )
    return {
        "requiredScopes": list(REQUIRED_SCOPES),
        "permissionTypes": {
            scope: published.get(scope, {
                "type": "unknown", "enabled": False,
            })
            for scope in REQUIRED_SCOPES
        },
        "missingScopes": missing,
        "adminConsentScopes": admin_required,
        "unavailableScopes": unavailable,
        "ownerBound": bool(owner_scopes),
        "tenantWideGrant": bool(all_principal),
        "ready": (
            not missing
            and not unavailable
            and bool(owner_scopes)
            and not all_principal
        ),
        "adminConsentRequiredByScope": bool(admin_required),
        "userConsentCanSupplyMissing": (
            bool(missing)
            and not admin_required
            and not unavailable
            and not all_principal
        ),
    }


def inspect(
    graph, *, client_id: str, owner_id: str
) -> dict[str, Any]:
    resources = graph_get(
        graph,
        "/servicePrincipals",
        **{
            "$filter": f"appId eq '{GRAPH_APP_ID}'",
            "$select": "id,appId,displayName,oauth2PermissionScopes",
        },
    )
    if len(resources) != 1:
        raise ValueError(
            "Microsoft Graph resource service principal is not unique."
        )
    clients = graph_get(
        graph,
        "/servicePrincipals",
        **{
            "$filter": f"appId eq '{client_id}'",
            "$select": "id,appId,displayName,accountEnabled",
        },
    )
    if len(clients) != 1 or clients[0].get("accountEnabled") is not True:
        raise ValueError(
            "The Teams E2E client service principal is missing or disabled."
        )
    resource = resources[0]
    client = clients[0]
    grants = graph_get(
        graph,
        f"/servicePrincipals/{client['id']}/oauth2PermissionGrants",
        **{
            "$select": (
                "clientId,consentType,principalId,resourceId,scope"
            )
        },
    )
    grants = [
        grant for grant in grants
        if grant.get("resourceId") == resource["id"]
    ]
    result = assess_consent(
        permissions=resource.get("oauth2PermissionScopes") or [],
        grants=grants,
        owner_id=owner_id,
    )
    return {
        **result,
        "client": {
            "appId": client_id,
            "displayName": client.get("displayName") or "",
        },
        "ownerPrincipalId": owner_id,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--client-id")
    parser.add_argument("--owner-id")
    parser.add_argument(
        "--consent",
        action="store_true",
        help=(
            "Open the approved developer browser sign-in so the user can "
            "grant delegated User scopes. No Graph grant is written by this script."
        ),
    )
    args = parser.parse_args()
    env = load_dotenv(args.env)
    client_id = args.client_id or env.get("TEAMS_E2E_GRAPH_CLIENT_ID", "")
    owner_id = args.owner_id or env.get("AGENT_OWNER_ID", "")
    if not client_id or not owner_id:
        parser.error(
            "TEAMS_E2E_GRAPH_CLIENT_ID and AGENT_OWNER_ID are required."
        )
    if args.consent:
        auth_helper.get_token(
            GRAPH_SCOPE, client_id=client_id, allow_interactive=True
        )
        time.sleep(2)
    os.environ["PP_AUTH_ALLOW_INTERACTIVE"] = "false"
    with auth_helper.get_session(GRAPH_SCOPE) as graph:
        result = inspect(
            graph, client_id=client_id, owner_id=owner_id
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if (
        result["ready"]
        and result["ownerBound"]
        and not result["tenantWideGrant"]
        and not result["adminConsentRequiredByScope"]
    ):
        return 0
    if (
        result["userConsentCanSupplyMissing"]
        and not result["adminConsentRequiredByScope"]
    ):
        print(
            "USER CONSENT REQUIRED: the missing scopes are delegated User "
            "scopes. Rerun with --consent in the approved browser. No "
            "directory admin role is needed unless the tenant user-consent "
            "policy blocks it.",
            file=sys.stderr,
        )
        return 2
    print(
        "ADMIN OR CLIENT CONFIGURATION REQUIRED: one or more scopes are "
        "unavailable or admin-only, or the client app is not correctly "
        "configured for delegated public-client sign-in.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
