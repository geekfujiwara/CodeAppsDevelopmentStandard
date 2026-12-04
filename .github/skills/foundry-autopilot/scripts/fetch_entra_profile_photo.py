#!/usr/bin/env python3
"""Fetch an approved Entra profile photo as a square PNG for Autopilot E2E."""

from __future__ import annotations

import argparse
import io
import os
import sys
from pathlib import Path

import requests
from PIL import Image, ImageOps

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
PHOTO_SIZE = 648
MAX_BYTES = 20_000_000


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), values[key.strip()])
    return values


def resolve_source(graph: requests.Session, upn: str) -> dict[str, str]:
    if not upn:
        response = graph.get(
            f"{GRAPH}/me",
            params={
                "$select": "id,displayName,userPrincipalName",
            },
            timeout=30,
        )
        response.raise_for_status()
        user = response.json()
    else:
        response = graph.get(
            f"{GRAPH}/users",
            params={
                "$filter": (
                    "userPrincipalName eq '"
                    + upn.replace("'", "''")
                    + "'"
                ),
                "$select": "id,displayName,userPrincipalName",
                "$top": 2,
            },
            timeout=30,
        )
        response.raise_for_status()
        users = response.json().get("value") or []
        if len(users) != 1:
            raise ValueError(
                "The selected Entra profile-photo source is missing or ambiguous."
            )
        user = users[0]
    if not user.get("id"):
        raise ValueError("The Entra profile-photo source has no user object ID.")
    return {
        "id": str(user["id"]),
        "displayName": str(user.get("displayName") or ""),
        "userPrincipalName": str(user.get("userPrincipalName") or upn),
    }


def normalize_photo(data: bytes) -> tuple[bytes, dict[str, int]]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("The Entra photo is empty or exceeds the 20 MB limit.")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            width, height = image.size
            if min(width, height) < 32:
                raise ValueError("The Entra photo is too small for a profile photo.")
            side = min(width, height)
            left = (width - side) // 2
            top = (height - side) // 2
            image = image.crop((left, top, left + side, top + side))
            image = image.resize(
                (PHOTO_SIZE, PHOTO_SIZE), Image.Resampling.LANCZOS
            )
            output = io.BytesIO()
            image.save(output, format="PNG")
    except (OSError, ValueError) as error:
        raise ValueError("The Entra response is not a decodable image.") from error
    return output.getvalue(), {
        "sourceWidth": width,
        "sourceHeight": height,
        "width": PHOTO_SIZE,
        "height": PHOTO_SIZE,
    }


def fetch_photo(graph: requests.Session, user_id: str) -> bytes:
    response = graph.get(
        f"{GRAPH}/users/{user_id}/photo/$value",
        timeout=60,
    )
    if response.status_code == 404:
        raise ValueError("The selected Entra user has no profile photo.")
    response.raise_for_status()
    return response.content


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument(
        "--upn",
        help=(
            "Photo source UPN. Default: AGENT_OWNER_UPN, then the signed-in "
            "developer's /me photo."
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("assets/profile.png"),
    )
    args = parser.parse_args()
    load_env(args.env)
    upn = (args.upn or os.getenv("AGENT_OWNER_UPN") or "").strip()

    standard = Path(__file__).resolve().parents[2] / "standard" / "scripts"
    sys.path.insert(0, str(standard))
    from auth_helper import get_session

    try:
        with get_session(GRAPH_SCOPE) as graph:
            user = resolve_source(graph, upn)
            normalized, evidence = normalize_photo(fetch_photo(graph, user["id"]))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        pending = args.out.with_name(args.out.name + ".pending")
        pending.write_bytes(normalized)
        pending.replace(args.out)
        print(
            f"OK: saved {args.out} from {user['displayName'] or user['userPrincipalName']} "
            f"({evidence['sourceWidth']}x{evidence['sourceHeight']} -> "
            f"{evidence['width']}x{evidence['height']})"
        )
        return 0
    except (OSError, ValueError, requests.RequestException) as error:
        print(f"Entra profile photo was not prepared: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
