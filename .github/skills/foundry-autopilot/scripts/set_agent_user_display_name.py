#!/usr/bin/env python3
"""Set and read back the hired Autopilot agent user's Entra display name."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import requests

GRAPH = "https://graph.microsoft.com/beta"
SCOPE = "https://graph.microsoft.com/.default"


def resolve_user(session: requests.Session, upn: str, user_id: str) -> dict:
    if user_id:
        response = session.get(
            f"{GRAPH}/users/{user_id}",
            params={
                "$select": "id,displayName,userPrincipalName,identityParentId"
            },
            timeout=60,
        )
    else:
        response = session.get(
            f"{GRAPH}/users/{upn}",
            params={
                "$select": "id,displayName,userPrincipalName,identityParentId"
            },
            timeout=60,
        )
    response.raise_for_status()
    user = response.json()
    if not user.get("identityParentId"):
        raise ValueError("The selected Entra user is not a hired agent user.")
    return user


def verify_identity(
    user: dict, *, expected_upn: str, identity_parent_id: str
) -> None:
    if (
        str(user.get("userPrincipalName") or "").casefold()
        != expected_upn.casefold()
        or str(user.get("identityParentId") or "").casefold()
        != identity_parent_id.casefold()
    ):
        raise ValueError(
            "The resolved agent user does not match the approved "
            "UPN/identityParentId tuple."
        )


def set_display_name(
    session: requests.Session,
    user: dict,
    display_name: str,
    *,
    expected_upn: str,
    identity_parent_id: str,
) -> dict:
    verify_identity(
        user,
        expected_upn=expected_upn,
        identity_parent_id=identity_parent_id,
    )
    if user.get("displayName") != display_name:
        response = session.patch(
            f"{GRAPH}/users/{user['id']}",
            json={"displayName": display_name},
            timeout=60,
        )
        response.raise_for_status()
    read_back = resolve_user(session, "", str(user["id"]))
    verify_identity(
        read_back,
        expected_upn=expected_upn,
        identity_parent_id=identity_parent_id,
    )
    if read_back.get("displayName") != display_name:
        raise ValueError("The agent user's display name did not read back exactly.")
    return read_back


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--upn")
    identity.add_argument("--user-id")
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--expected-upn", required=True)
    parser.add_argument("--identity-parent-id", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    display_name = args.display_name.strip()
    if (
        not display_name
        or len(display_name) > 64
        or any(character in display_name for character in "\r\n\0")
    ):
        parser.error("--display-name must be a non-empty single-line value.")
    if args.user_id and not re.fullmatch(
        r"[0-9a-fA-F-]{36}", args.user_id
    ):
        parser.error("--user-id must be an Entra object ID.")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", args.identity_parent_id):
        parser.error("--identity-parent-id must be an Entra object ID.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", args.expected_upn):
        parser.error("--expected-upn must be a UPN.")

    standard = Path(__file__).resolve().parents[2] / "standard" / "scripts"
    sys.path.insert(0, str(standard))
    from auth_helper import get_session

    try:
        with get_session(SCOPE) as graph:
            user = resolve_user(graph, args.upn or "", args.user_id or "")
            verify_identity(
                user,
                expected_upn=args.expected_upn,
                identity_parent_id=args.identity_parent_id,
            )
            actual = (
                user
                if args.check
                else set_display_name(
                    graph,
                    user,
                    display_name,
                    expected_upn=args.expected_upn,
                    identity_parent_id=args.identity_parent_id,
                )
            )
            if actual.get("displayName") != display_name:
                if args.check:
                    print(
                        f"MISMATCH: {actual.get('displayName')} != {display_name}",
                        file=sys.stderr,
                    )
                    return 1
                raise ValueError("The display name read-back changed.")
            print(
                f"OK: agent display name is {actual['displayName']} "
                f"<{actual.get('userPrincipalName')}>"
            )
            return 0
    except (OSError, ValueError, requests.RequestException) as error:
        print(f"Agent display name was not verified: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
