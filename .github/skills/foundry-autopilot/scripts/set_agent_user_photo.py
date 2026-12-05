#!/usr/bin/env python3
"""Set the profile photo of an Agent 365 agent *instance*'s agentic user.

The Teams package icon and the agentic user's profile photo are two different
things. The package icon is what appears in the Teams app catalog and in the
chat header; the profile photo is what appears on the profile card, in the
people picker, and as the sender avatar on mail the agent sends. Uploading the
Teams package does **not** set the profile photo -- it has to be pushed to
Microsoft Graph separately, once per instance.

Agentic users are real directory objects (``#microsoft.graph.agentUser``), so
the ordinary ``PUT /users/{id}/photo/$value`` endpoint applies. Graph accepts
JPEG here, so a PNG icon is converted and downscaled to 648x648 first.

Requires Microsoft Graph ``ProfilePhoto.ReadWrite.All`` or ``User.ReadWrite.All``
(User Administrator or Global Administrator). Do not create an foundry-autopilot-specific
login cache; use the standard auth_helper cache for delegated tokens and an
existing Azure CLI context only for Azure CLI operations.

Usage:
    python scripts/set_agent_user_photo.py --upn agent-user@contoso.onmicrosoft.com
    python scripts/set_agent_user_photo.py --instance-name "秘書 ミーナ" --icon assets/agent-icon.png
    python scripts/set_agent_user_photo.py --upn <upn> --check
"""
from __future__ import annotations

import argparse
import io
import math
import os
import re
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageChops, ImageOps, ImageStat

GRAPH = "https://graph.microsoft.com/v1.0"
BETA_GRAPH = "https://graph.microsoft.com/beta"
# Graph's documented recommended maximum for profile photos.
PHOTO_SIZE = 648
COMPARE_SIZE = 64
MAX_RMS_DIFFERENCE = 6.0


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


def resolve_icon(icon: str | None) -> Path:
    """Resolve --icon / $AGENT_ICON the same way build_teams_package.py does."""
    icon = icon or os.environ.get("AGENT_ICON") or "assets/agent-icon.png"
    path = Path(icon)
    if path.is_file():
        return path
    raise SystemExit(f"Icon not found: {icon}")


def resolve_agent_user(
    graph: requests.Session,
    upn: str | None,
    instance_name: str | None,
    user_id: str | None = None,
) -> dict:
    """Find the agentic user backing the instance."""
    if user_id:
        response = graph.get(
            f"{BETA_GRAPH}/users/{user_id}",
            params={
                "$select": (
                    "id,displayName,userPrincipalName,identityParentId"
                )
            },
            timeout=30,
        )
        response.raise_for_status()
        return response.json()
    field, value = ("userPrincipalName", upn) if upn else ("displayName", instance_name or "")
    escaped = value.replace("'", "''")
    response = graph.get(f"{BETA_GRAPH}/users", params={
        "$filter": f"{field} eq '{escaped}'",
        "$select": (
            "id,displayName,userPrincipalName,identityParentId"
        ),
        "$top": 2,
    }, timeout=30)
    response.raise_for_status()
    users = response.json()["value"]
    if not users:
        raise SystemExit(
            "Agentic user not found. Create the instance in the Microsoft 365 admin "
            "center first, then retry."
        )
    if len(users) > 1:
        listing = "\n".join(f"  {u['userPrincipalName']}  {u['displayName']}" for u in users)
        raise SystemExit(f"Multiple matches; rerun with --upn:\n{listing}")
    return users[0]


def verify_agent_user(
    user: dict, expected_upn: str, identity_parent_id: str
) -> None:
    if (
        str(user.get("userPrincipalName") or "").casefold()
        != expected_upn.casefold()
        or str(user.get("identityParentId") or "").casefold()
        != identity_parent_id.casefold()
    ):
        raise ValueError(
            "The profile-photo target does not match the approved "
            "agent user UPN/identityParentId tuple."
        )


def to_jpeg(path: Path) -> bytes:
    try:
        with Image.open(path) as opened:
            img = ImageOps.exif_transpose(opened).convert("RGB")
            img = ImageOps.fit(
                img,
                (PHOTO_SIZE, PHOTO_SIZE),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.4),
            )
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=90)
            return buf.getvalue()
    except (OSError, ValueError) as error:
        raise ValueError(f"Profile photo is not a decodable image: {path}") from error


def photo_evidence(expected: bytes, actual: bytes) -> dict:
    try:
        with (
            Image.open(io.BytesIO(expected)) as expected_image,
            Image.open(io.BytesIO(actual)) as actual_image,
        ):
            expected_rgb = ImageOps.fit(
                expected_image.convert("RGB"),
                (COMPARE_SIZE, COMPARE_SIZE),
                method=Image.Resampling.LANCZOS,
            )
            actual_rgb = ImageOps.fit(
                actual_image.convert("RGB"),
                (COMPARE_SIZE, COMPARE_SIZE),
                method=Image.Resampling.LANCZOS,
            )
            rms = math.sqrt(
                sum(value * value for value in ImageStat.Stat(
                    ImageChops.difference(expected_rgb, actual_rgb)
                ).rms)
                / 3
            )
            width, height = actual_image.size
    except (OSError, ValueError) as error:
        raise ValueError("The agent profile photo could not be decoded.") from error
    return {
        "width": width,
        "height": height,
        "rmsDifference": round(rms, 4),
        "matches": rms <= MAX_RMS_DIFFERENCE,
    }


def read_photo(
    graph: requests.Session, photo_url: str
) -> requests.Response:
    response = graph.get(f"{photo_url}/$value", timeout=60)
    for attempt in range(3):
        if response.status_code != 404:
            return response
        if attempt < 2:
            time.sleep(2)
            response = graph.get(f"{photo_url}/$value", timeout=60)
    return response


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--upn", help="Agentic user UPN, e.g. agent-user@contoso.onmicrosoft.com.")
    group.add_argument("--instance-name", help="Agent instance display name.")
    group.add_argument("--user-id", help="Approved hired agent user object ID.")
    parser.add_argument("--icon", help="Icon file path. Defaults to $AGENT_ICON.")
    parser.add_argument("--expected-upn")
    parser.add_argument("--identity-parent-id")
    parser.add_argument("--check", action="store_true", help="Only report the current photo state.")
    parser.add_argument("--env", default=".env")
    args = parser.parse_args()

    load_env(Path(args.env))
    upn = (
        ""
        if args.user_id
        else args.upn or os.environ.get("AGENT_UPN", "")
    )
    instance_name = args.instance_name or (
        None if upn or args.user_id else os.environ.get("AGENT_DISPLAY_NAME")
    )
    if not (upn or instance_name or args.user_id):
        parser.error(
            "--upn, --instance-name, or --user-id is required."
        )
    if not args.check and not (
        args.expected_upn and args.identity_parent_id
    ):
        parser.error(
            "Photo writes require --expected-upn and --identity-parent-id."
        )
    if args.identity_parent_id and not re.fullmatch(
        r"[0-9a-fA-F-]{36}", args.identity_parent_id
    ):
        parser.error("--identity-parent-id must be an Entra object ID.")
    if args.user_id and not re.fullmatch(r"[0-9a-fA-F-]{36}", args.user_id):
        parser.error("--user-id must be an Entra object ID.")

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "standard" / "scripts"))
    from auth_helper import get_session

    try:
        with get_session("https://graph.microsoft.com/.default") as graph:
            user = resolve_agent_user(
                graph, upn, instance_name, args.user_id
            )
            if args.expected_upn and args.identity_parent_id:
                verify_agent_user(
                    user,
                    args.expected_upn,
                    args.identity_parent_id,
                )
            print(f"agentic user : {user['displayName']} <{user['userPrincipalName']}>")
            photo_url = f"{GRAPH}/users/{user['id']}/photo"
            expected = None
            if not args.check:
                icon = resolve_icon(args.icon)
                print(f"icon         : {icon}")
                expected = to_jpeg(icon)
                response = graph.put(f"{photo_url}/$value", headers={"Content-Type": "image/jpeg"},
                                     data=expected, timeout=60)
                response.raise_for_status()
            response = graph.get(photo_url, timeout=30)
            if args.check and response.status_code == 404:
                print("MISSING: no profile photo is set. Rerun without --check to upload one.")
                return 1
            response.raise_for_status()
            meta = response.json()
            if args.check and args.icon:
                expected = to_jpeg(resolve_icon(args.icon))
            if expected is not None:
                actual = read_photo(graph, photo_url)
                actual.raise_for_status()
                evidence = photo_evidence(expected, actual.content)
                if not evidence["matches"]:
                    raise ValueError(
                        "The uploaded agent photo does not match the selected image: "
                        f"RMS={evidence['rmsDifference']}."
                    )
                print(
                    f"{'OK' if args.check else 'Uploaded'}: "
                    f"{meta['width']}x{meta['height']} "
                    f"{meta.get('@odata.mediaContentType')} "
                    f"image-match RMS={evidence['rmsDifference']}"
                )
            else:
                print(
                    f"{'OK' if args.check else 'Uploaded'}: "
                    f"{meta['width']}x{meta['height']} "
                    f"{meta.get('@odata.mediaContentType')}"
                )
    except (OSError, ValueError, requests.RequestException) as exc:
        print(f"Profile photo request failed: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
