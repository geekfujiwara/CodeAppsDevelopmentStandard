#!/usr/bin/env python3
"""Ensure the Autopilot project has a Foundry code/web toolbox.

The toolbox is provisioned before the hosted-agent version so the initial runtime never publishes
with a nonexistent ``FOUNDRY_TOOLBOX_ENDPOINT``. Existing versions are read back and reused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import CodeInterpreterToolboxTool, WebSearchToolboxTool
from azure.core.exceptions import HttpResponseError

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
REQUIRED_TOOL_TYPES = {"code_interpreter", "web_search"}


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def toolbox_name(env: dict[str, str]) -> str:
    name = env.get("FOUNDRY_TOOLBOX_NAME") or f"{env['AGENT_NAME']}-runtime-tools"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name):
        raise ValueError("FOUNDRY_TOOLBOX_NAME must be a lowercase Foundry resource name.")
    return name


def desired_tools() -> list:
    return [
        WebSearchToolboxTool(description="Search current public information with citations."),
        CodeInterpreterToolboxTool(description="Run Python in a managed sandbox and create verifiable files."),
    ]


def tool_types(version) -> set[str]:
    return {str(tool.type) for tool in (version.tools or [])}


def tool_type_document(version) -> list[str]:
    return sorted(tool_types(version))


def get_current(client, name: str):
    try:
        box = client.toolboxes.get(name)
    except HttpResponseError as error:
        if error.status_code == 404:
            return None
        raise
    if not box.default_version:
        return None
    return client.toolboxes.get_version(name, str(box.default_version))


def endpoint(project: str, name: str) -> str:
    return f"{project.rstrip('/')}/toolboxes/{name}/mcp?api-version=v1"


def write_endpoint(path: Path, value: str) -> None:
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    updated = False
    for index, line in enumerate(lines):
        if line.partition("=")[0].strip() == "FOUNDRY_TOOLBOX_ENDPOINT":
            lines[index] = f"FOUNDRY_TOOLBOX_ENDPOINT={value}"
            updated = True
            break
    if not updated:
        lines.append(f"FOUNDRY_TOOLBOX_ENDPOINT={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def plan(project: str, name: str, current) -> dict:
    return {
        "project": project,
        "toolbox": name,
        "endpoint": endpoint(project, name),
        "requiredTools": sorted(REQUIRED_TOOL_TYPES),
        "currentVersion": str(current.version) if current else None,
        "currentTools": tool_type_document(current) if current else [],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--check", action="store_true", help="Read only; require both toolbox tools.")
    parser.add_argument("--execute", action="store_true", help="Create or update the immutable toolbox version.")
    args = parser.parse_args()
    if args.check and args.execute:
        parser.error("--check and --execute are mutually exclusive.")

    load_env(args.env)
    try:
        project = (os.environ.get("FOUNDRY_PROJECT_ENDPOINT") or "").strip().rstrip("/")
        if not project.startswith("https://") or "/api/projects/" not in project:
            raise ValueError("FOUNDRY_PROJECT_ENDPOINT is not a verified Foundry project endpoint.")
        if not os.environ.get("AGENT_NAME"):
            raise ValueError("AGENT_NAME is required.")
        name = toolbox_name(os.environ)
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "standard" / "scripts"))
        from auth_helper import get_credential

        with AIProjectClient(endpoint=project, credential=get_credential()) as client:
            current = get_current(client, name)
            state = plan(project, name, current)
            digest = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
            print(json.dumps(state, ensure_ascii=False, indent=2))
            print(f"PLAN_HASH={digest}")
            ready = bool(current) and REQUIRED_TOOL_TYPES <= tool_types(current)
            if args.check:
                if not ready:
                    raise ValueError("The default toolbox does not contain web_search and code_interpreter.")
                print("OK: Foundry toolbox is ready and the default version exposes both required tools.")
                return 0
            if not args.execute:
                print("DRY-RUN: no toolbox version was created or promoted.")
                return 0 if ready else 2
            if not ready:
                created = client.toolboxes.create_version(
                    name=name,
                    description="Autopilot runtime tools: current web search and sandboxed Python.",
                    tools=desired_tools(),
                )
                client.toolboxes.update(name=name, default_version=str(created.version))
                current = get_current(client, name)
                if not current or str(current.version) != str(created.version):
                    raise ValueError("The new toolbox version did not become the default.")
            actual = tool_types(current)
            if not REQUIRED_TOOL_TYPES <= actual:
                raise ValueError("Toolbox read-back is missing web_search or code_interpreter.")
            value = endpoint(project, name)
            write_endpoint(args.env, value)
            print(f"OK: {name} version {current.version} → {value}")
            return 0
    except (HttpResponseError, OSError, KeyError, ValueError) as error:
        print(f"FOUNDRY TOOLBOX NOT READY: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
