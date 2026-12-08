#!/usr/bin/env python3
"""Deploys the self-hosted agent's code and registers the Agent 365 blueprint endpoint.

Split out of ``deploy_ai_teammate.py`` because the two secret-bearing steps below must be the
only place that ever sees the blueprint client secret:

  1. If ``A365_AGENT_BLUEPRINT_ID`` is not yet known, creates the blueprint
     (``a365 setup blueprint -n <agent> --no-endpoint``) and reads the id back from
     ``a365.generated.config.json`` — never from the secret ``a365`` prints to stdout.
  2. ``dotnet publish`` -> zip -> ``az webapp deploy`` -> ``az webapp restart``.
  3. Rotates the blueprint's client secret (``az ad app credential reset --append``), captures it
     into a local variable, immediately injects it as the App Service connection-string setting,
     then discards the variable. The secret is never printed, logged, or written to a file.
  4. Registers the messaging endpoint
     (``a365 setup blueprint --endpoint-only --messaging-endpoint ...``).

This mirrors references/self-hosted-agent.md and SKILL.md Step 6 exactly (same commands, same
order); it exists so ``deploy_ai_teammate.py --execute`` does not skip them.

Usage:
    python scripts/deploy_agent_webapp.py --target . --env .env
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REQUIRED_ENV = (
    "AGENT_NAME",
    "AZURE_RESOURCE_GROUP",
    "AZURE_TENANT_ID",
    "AZURE_SUBSCRIPTION_ID",
)
SKILLS_DIR = Path(__file__).resolve().parents[2]
AZURE_TARGET_SCRIPT = SKILLS_DIR / "azure-infra" / "scripts" / "resolve_azure_target.py"
APP_SERVICE_DEPLOY_SCRIPT = SKILLS_DIR / "azure-infra" / "scripts" / "deploy_app_service_zip.py"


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
    return values


def update_env(path: Path, values: dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    remaining = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            lines[i] = f"{key}={remaining.pop(key)}"
    lines.extend(f"{k}={v}" for k, v in remaining.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run(command: list[str], cwd: Path, *, capture: bool = False) -> subprocess.CompletedProcess:
    """Runs *command* without shell-interpreted input. Never pass a secret in *command* unless
    *capture* is True (capture=True results are never printed by this script's own callers).

    Executables are resolved explicitly, including Windows `.cmd` shims, and no shell is used.
    """
    executable = shutil.which(command[0])
    if executable is None:
        raise FileNotFoundError(f"Command not found: {command[0]}")
    return subprocess.run(
        [executable, *command[1:]], cwd=cwd, check=True,
        capture_output=capture, text=True if capture else None,
        encoding="utf-8" if capture else None, errors="replace" if capture else None,
        shell=False,
    )


def ensure_blueprint(agent_name: str, cwd: Path) -> str:
    """Returns the blueprint appId, creating the blueprint (without an endpoint) if missing.

    Never prints the command's stdout: `a365 setup blueprint` prints the client secret in plain
    text, and this script's job is to make sure that text never reaches a log or a chat surface.
    """
    config_path = cwd / "a365.generated.config.json"
    if not config_path.is_file():
        print("  a365 setup blueprint --no-endpoint (output withheld: contains a client secret)")
        _run(["a365", "setup", "blueprint", "-n", agent_name, "--no-endpoint"], cwd, capture=True)
        scrub_appsettings(cwd)
    data = json.loads(config_path.read_text(encoding="utf-8"))
    blueprint_id = data.get("agentBlueprintId")
    if not blueprint_id:
        raise SystemExit(f"{config_path} has no agentBlueprintId")
    return blueprint_id


def ensure_a365_config(agent_name: str, display_name: str, tenant_id: str, endpoint: str, cwd: Path) -> None:
    """Writes the input config `--endpoint-only` requires.

    `-n/--agent-name` only removes the config requirement for a *full* setup. `--endpoint-only`
    still reads `a365.config.json` and fails with `Configuration file not found.` (and then with
    `agentIdentityDisplayName is required.`) without it, after the deploy has already happened.
    """
    path = cwd / "a365.config.json"
    config = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    config.setdefault("agentName", agent_name)
    config.setdefault("agentIdentityDisplayName", display_name or agent_name)
    if tenant_id:
        config.setdefault("tenantId", tenant_id)
    config["messagingEndpoint"] = endpoint
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _strip_client_secrets(node) -> int:
    count = 0
    if isinstance(node, dict):
        for key in [key for key in node if key == "ClientSecret"]:
            del node[key]
            count += 1
        for value in node.values():
            count += _strip_client_secrets(value)
    elif isinstance(node, list):
        for item in node:
            count += _strip_client_secrets(item)
    return count


def scrub_appsettings(cwd: Path) -> None:
    """Undo the two changes `a365 setup blueprint` makes to appsettings.json on every run.

    The CLI stamps the blueprint client secret into the file **in plain text** and flips
    `TokenValidation.Enabled` to false. The App Service already gets the secret as an app setting
    (which overrides the file), so leaving it on disk only risks committing a live credential, and
    an agent deployed with token validation off accepts unsigned inbound requests.
    """
    path = cwd / "appsettings.json"
    if not path.is_file():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    removed = _strip_client_secrets(data)
    validation = data.get("TokenValidation")
    restored = isinstance(validation, dict) and validation.get("Enabled") is False
    if restored:
        validation["Enabled"] = True
    if removed or restored:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  scrubbed appsettings.json (secrets removed: {removed}, token validation restored: {restored})")


def resolve_azure_target(env: dict[str, str], target: Path) -> None:
    print("  resolve Azure tenant/subscription")
    _run(
        [
            sys.executable,
            str(AZURE_TARGET_SCRIPT),
            "--tenant-id",
            env["AZURE_TENANT_ID"],
            "--subscription-id",
            env["AZURE_SUBSCRIPTION_ID"],
            "--authenticate",
            "--select",
        ],
        target,
    )


def deploy_prebuilt_zip(
    target: Path,
    env: dict[str, str],
    resource_group: str,
    app_name: str,
    zip_path: Path,
) -> None:
    state_dir = target / ".mcp"
    digest_hash = hashlib.sha256()
    with zip_path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest_hash.update(chunk)
    digest = digest_hash.hexdigest()
    plan_path = state_dir / f"agent-webapp-deploy-{digest[:12]}.plan.json"
    command = [
        sys.executable,
        str(APP_SERVICE_DEPLOY_SCRIPT),
        "plan",
        "--tenant-id",
        env["AZURE_TENANT_ID"],
        "--subscription-id",
        env["AZURE_SUBSCRIPTION_ID"],
        "--resource-group",
        resource_group,
        "--app-name",
        app_name,
        "--zip",
        str(zip_path),
        "--health-path",
        "/",
        "--health-status",
        "200",
        "--protected-path",
        "/api/messages",
        "--protected-method",
        "POST",
        "--protected-status",
        "401",
        "--out",
        str(plan_path),
    ]
    planned = _run(command, target, capture=True)
    match = re.search(r"^PLAN_HASH=([0-9a-f]{64})\s*$", planned.stdout, re.MULTILINE)
    if not match:
        raise SystemExit("App Service deploy plan did not return PLAN_HASH.")
    _run(
        [
            sys.executable,
            str(APP_SERVICE_DEPLOY_SCRIPT),
            "apply",
            "--plan",
            str(plan_path),
            "--expected-hash",
            match.group(1),
            "--timeout",
            "900",
        ],
        target,
    )


def resume_incomplete_deployment(target: Path) -> bool:
    state_dir = target / ".mcp"
    incomplete: list[tuple[Path, dict, dict]] = []
    for plan_path in sorted(state_dir.glob("agent-webapp-deploy-*.plan.json")):
        state_path = plan_path.with_suffix(plan_path.suffix + ".state.json")
        if not state_path.is_file():
            continue
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise SystemExit(
                f"Cannot inspect App Service deployment state for {plan_path}; "
                "no new ZIP was submitted. Repair or explicitly archive the state files."
            ) from error
        if state.get("phase") not in {"completed", "failed"}:
            incomplete.append((plan_path, plan, state))
    if not incomplete:
        return False
    if len(incomplete) != 1:
        raise SystemExit(
            "Multiple unfinished App Service deployments exist. Inspect .mcp state files; "
            "no new ZIP or retry was sent."
        )
    plan_path, plan, state = incomplete[0]
    print(
        f"  resuming App Service deployment {state.get('deploymentId') or '<awaiting read-back>'}"
    )
    _run(
        [
            sys.executable,
            str(APP_SERVICE_DEPLOY_SCRIPT),
            "resume",
            "--plan",
            str(plan_path),
            "--expected-hash",
            str(plan["planHash"]),
            "--timeout",
            "900",
        ],
        target,
    )
    return True


def publish_and_deploy(
    target: Path,
    resource_group: str,
    app_name: str,
    env: dict[str, str],
) -> None:
    if resume_incomplete_deployment(target):
        verify_deployed_prompt(target, app_name)
        print(f"  az webapp restart -> {app_name}")
        _run(["az", "webapp", "restart", "-g", resource_group, "-n", app_name], target)
        return

    publish_dir = target / "publish"
    if publish_dir.exists():
        shutil.rmtree(publish_dir)
    csproj = next(target.glob("*.csproj"), None)
    if csproj is None:
        raise SystemExit(f"No .csproj found under {target}")

    print(f"  dotnet publish -c Release -o {publish_dir}")
    _run(["dotnet", "publish", str(csproj), "-c", "Release", "-o", str(publish_dir)], target)

    zip_path = target / "publish.zip"
    zip_path.unlink(missing_ok=True)
    print(f"  zipping {publish_dir} -> {zip_path}")
    shutil.make_archive(str(publish_dir), "zip", root_dir=str(publish_dir))

    print(f"  safe App Service plan/apply -> {app_name}")
    deploy_prebuilt_zip(target, env, resource_group, app_name, zip_path)
    verify_deployed_prompt(target, app_name)
    print(f"  az webapp restart -> {app_name}")
    _run(["az", "webapp", "restart", "-g", resource_group, "-n", app_name], target)


def verify_deployed_prompt(target: Path, app_name: str) -> None:
    """Reads the deployed system prompt back and compares its size with the local one.

    A deployment endpoint can fail after Kudu accepted a ZIP or before it did. The generic deploy
    helper resolves that outcome from deployment history; this additional read-back catches stale
    application content without treating ``az webapp deploy`` exit status as sufficient proof.
    """
    local = target / "prompts" / "system.md"
    if not local.is_file():
        return
    expected = len(local.read_bytes())
    token = _run(
        ["az", "account", "get-access-token", "--resource", "https://management.azure.com",
         "--query", "accessToken", "-o", "tsv"],
        target, capture=True,
    ).stdout.strip()
    body = json.dumps({"command": "wc -c < /home/site/wwwroot/prompts/system.md", "dir": "/home"})
    request = urllib.request.Request(
        f"https://{app_name}.scm.azurewebsites.net/api/command",
        data=body.encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            deployed = int(json.loads(response.read().decode("utf-8")).get("Output", "0").strip())
    except (urllib.error.URLError, ValueError, KeyError) as error:
        raise SystemExit(
            "Could not read the deployed prompt back; deployment is not verified. "
            f"Resolve the read-back error before completion ({error})."
        ) from error
    if deployed != expected:
        raise SystemExit(
            f"Deployment did not take: prompts/system.md is {deployed} bytes on {app_name} but "
            f"{expected} bytes locally. Resume/read back the deployment; create a new approved "
            "plan only after confirming that the previous upload was not accepted."
        )
    print(f"  read-back OK: prompts/system.md {deployed} bytes")


def rotate_and_inject_secret(resource_group: str, app_name: str, blueprint_id: str, agent_name: str, target: Path) -> None:
    """Rotates the blueprint client secret and injects it as an App Service app setting.

    The secret only ever exists in the local ``secret`` variable between these two calls; it is
    never printed, returned, or written to a file, and ``--append`` keeps the existing credential
    valid until this one is confirmed (a bad rotation must not lock the agent out).
    """
    print("  az ad app credential reset --append (secret withheld)")
    result = _run([
        "az", "ad", "app", "credential", "reset", "--id", blueprint_id, "--append",
        "--display-name", f"{agent_name}-agent", "--years", "1", "--query", "password", "-o", "tsv",
    ], target, capture=True)
    secret = result.stdout.strip()
    try:
        print("  az webapp config appsettings set -> ClientSecret (value withheld)")
        _run([
            "az", "webapp", "config", "appsettings", "set", "-g", resource_group, "-n", app_name,
            "--settings", f"Connections__ServiceConnection__Settings__ClientSecret={secret}",
        ], target, capture=True)
    finally:
        secret = ""  # noqa: F841 - best-effort scrub of the local reference before it goes out of scope
        del secret


def register_endpoint(agent_name: str, endpoint: str, cwd: Path) -> None:
    print(f"  a365 setup blueprint --endpoint-only --messaging-endpoint {endpoint}")
    _run(["a365", "setup", "blueprint", "-n", agent_name, "--endpoint-only", "--messaging-endpoint", endpoint], cwd)
    scrub_appsettings(cwd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", type=Path, default=Path("."))
    parser.add_argument("--env", type=Path, default=None)
    args = parser.parse_args()

    target = args.target.resolve()
    env_path = args.env or (target / ".env")
    env = {**load_env(env_path), **os.environ}

    missing = [key for key in REQUIRED_ENV if not env.get(key)]
    if missing:
        print(f"ERROR: .env is missing {', '.join(missing)}", file=sys.stderr)
        return 2

    agent_name = env["AGENT_NAME"]
    resource_group = env["AZURE_RESOURCE_GROUP"]
    app_name = env.get("AGENT_WEBAPP_NAME") or f"{agent_name}-agent"
    endpoint = env.get("AGENT_MESSAGING_ENDPOINT") or f"https://{app_name}.azurewebsites.net/api/messages"

    print("[1/4] agent identity blueprint")
    resolve_azure_target(env, target)
    blueprint_id = ensure_blueprint(agent_name, target)
    if env.get("A365_AGENT_BLUEPRINT_ID") != blueprint_id:
        update_env(env_path, {"A365_AGENT_BLUEPRINT_ID": blueprint_id})
    ensure_a365_config(
        agent_name, env.get("AGENT_DISPLAY_NAME", ""), env.get("AZURE_TENANT_ID", ""), endpoint, target
    )

    print("[2/4] publish + deploy")
    publish_and_deploy(target, resource_group, app_name, env)

    print("[3/4] rotate blueprint client secret")
    rotate_and_inject_secret(resource_group, app_name, blueprint_id, agent_name, target)

    print("[4/4] register messaging endpoint")
    register_endpoint(agent_name, endpoint, target)

    print(f"OK: {app_name} deployed and blueprint endpoint registered ({endpoint})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
