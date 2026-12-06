#!/usr/bin/env python3
"""Scaffold, publish and verify a Foundry Autopilot. No shared-bot fallback.

Default: execute. --plan is local only. --resume continues after approval/hire;
it never republishes the template. Private API approvals and sign-in stay human gates.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass


def skill_root(target: Path) -> Path:
    candidates: list[Path] = []
    configured = (os.environ.get("FOUNDRY_AUTOPILOT_SKILL_ROOT") or "").strip()
    if configured:
        candidates.append(Path(configured))
    local = target / "first-stage.local.json"
    if local.is_file():
        value = json.loads(local.read_text(encoding="utf-8")).get("skillRoot")
        if isinstance(value, str):
            candidates.append(Path(value))
    candidates.append(Path(__file__).resolve().parents[1])
    candidates.append(target / ".github" / "skills" / "foundry-autopilot")
    for parent in (target, *target.parents):
        candidates.append(parent / ".github" / "skills" / "foundry-autopilot")
    for root in candidates:
        if (root / "scripts" / "scaffold_ai_teammate.py").is_file():
            return root
    raise ValueError(
        "Skill installation not found. Set FOUNDRY_AUTOPILOT_SKILL_ROOT, "
        "or provide the repository's .github/skills/foundry-autopilot directory."
    )


SCAFFOLD_PREPARATION_ENTRIES = {
    ".env", ".env.example", ".git", ".github", ".gitignore", ".vscode",
    "README.md", "LICENSE", "assets", "spec", "infra",
    "decisions.json", "first-stage.decisions.json",
}


def require_prepared_scaffold_target(target: Path, decisions_file: Path) -> None:
    if not target.exists():
        return
    allowed = set(SCAFFOLD_PREPARATION_ENTRIES)
    if decisions_file.parent == target:
        allowed.add(decisions_file.name)
    unexpected = sorted(
        path.name for path in target.iterdir()
        if path.name not in allowed
    )
    if unexpected:
        raise ValueError(
            "The scaffold route is only for an empty or prepared target. "
            "Existing generated/application files were found: "
            + ", ".join(unexpected[:12])
            + ". Use --route existing-audit for that project."
        )


def validate_decisions(decisions: dict) -> None:
    if decisions.get("hosting", "foundry-autopilot") != "foundry-autopilot":
        raise ValueError("First stage requires hosting=foundry-autopilot. No fallback is allowed.")
    if decisions.get("runtime", "copilot-sdk") != "copilot-sdk":
        raise ValueError("First stage requires runtime=copilot-sdk.")
    if decisions.get("projectRoute", "scaffold") not in ("scaffold", "existing-audit"):
        raise ValueError("projectRoute must be scaffold or existing-audit.")
    if decisions.get("projectRoute", "scaffold") == "existing-audit":
        return
    for key in ("externalEmailEnabled", "imageGenerationEnabled"):
        if type(decisions.get(key)) is not bool:
            raise ValueError(f"Missing boolean answer: {key}")
    if not decisions.get("agentName") or not decisions.get("displayName"):
        raise ValueError("agentName and displayName are required (derive kebab-case from the supplied name).")
    if any(character in str(decisions["displayName"]) for character in "\r\n"):
        raise ValueError("The display name must be a single line.")
    resource_group = decisions.get("resourceGroup")
    if (not isinstance(resource_group, dict)
            or resource_group.get("mode") not in ("new", "existing")):
        raise ValueError("Confirm resourceGroup.mode (new/existing). All Azure resources are new in one group.")
    group_name = resource_group.get("name", "")
    if not isinstance(group_name, str) or (resource_group["mode"] == "existing" and not group_name.strip()):
        raise ValueError("Confirm the existing resourceGroup.name.")
    foundry = decisions.get("foundryProject")
    if foundry is not None:
        if not isinstance(foundry, dict) or foundry.get("mode") != "existing":
            raise ValueError("foundryProject.mode must be existing when a Foundry project is reused.")
        for key in ("account", "project", "location"):
            if not isinstance(foundry.get(key), str) or not foundry[key].strip():
                raise ValueError(f"foundryProject.{key} is required.")
        if resource_group["mode"] != "existing":
            raise ValueError("An existing Foundry project requires an existing resourceGroup.")
    image = decisions.get("profileImage") or {}
    if not isinstance(image, dict) or image.get("mode") not in (
        "file", "generate", "entra",
    ):
        raise ValueError("profileImage.mode must be file, generate, or entra.")
    if image["mode"] == "file" and not image.get("path"):
        raise ValueError("profileImage.path is required when mode is file.")
    if image["mode"] == "generate" and not image.get("prompt"):
        raise ValueError("profileImage.prompt is required when mode is generate.")
    if image["mode"] == "generate" and decisions.get("imageGenerationEnabled") is not True:
        raise ValueError("profileImage.mode=generate requires imageGenerationEnabled=true.")
    if image["mode"] == "entra" and image.get("upn") and not isinstance(image["upn"], str):
        raise ValueError("profileImage.upn must be a string when mode=entra.")
    styles = decisions.get("communicationStyle") or {}
    if not isinstance(styles, dict):
        raise ValueError("communicationStyle must be an object.")
    for audience in ("internal", "external"):
        style = styles.get(audience) or {}
        if not isinstance(style, dict) or style.get("tone") not in ("formal", "friendly") or type(style.get("emoji")) is not bool:
            raise ValueError(f"communicationStyle.{audience} requires tone and emoji.")


def approval(target: Path) -> dict:
    publication = json.loads((target / "autopilot-publication.json").read_text(encoding="utf-8"))
    evidence = json.loads((target / "autopilot-approval.json").read_text(encoding="utf-8"))
    for key in ("agentName", "blueprintClientId", "teamsAppId", "titleId"):
        if not publication.get(key) or evidence.get(key) != publication[key]:
            raise ValueError(f"Approval is not bound to the published template: {key}")
    if evidence.get("templateType") != "Agent template" or not evidence.get("hiredUserId"):
        raise ValueError("M365 Type=Agent template and Teams hire must be verified in the integrated browser.")
    if evidence.get("frontierLicenseAssigned") is not True:
        raise ValueError("Assign Microsoft 365 Frontier for Autopilot to the hired user first.")
    # Container-only updates create newer runtime versions behind the same hired
    # template. The active runtime is independently bound to this blueprint by
    # the E2E runner, while these template IDs remain unchanged across versions.
    evidence = dict(evidence)
    evidence["latestPublishedRuntimeVersion"] = publication.get("version")
    return evidence


def write_state(target: Path, status: str, **values: object) -> None:
    target.mkdir(parents=True, exist_ok=True)
    (target / "first-stage-state.json").write_text(
        json.dumps({"status": status, **values}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--route", choices=("scaffold", "existing-audit"))
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--apply", action="store_true", help="Apply an existing-audit plan by exact hash.")
    parser.add_argument("--expected-plan-hash")
    parser.add_argument("--allow-managed-overwrite", action="store_true")
    parser.add_argument("--deploy-existing", action="store_true")
    parser.add_argument("--confirm-existing-template", action="store_true")
    parser.add_argument("--post-e2e", action="store_true")
    parser.add_argument("--model", help="New chat model selected from the live catalogue")
    parser.add_argument("--model-version")
    parser.add_argument("--model-sku")
    parser.add_argument("--model-location")
    args = parser.parse_args()
    target = args.target.resolve()
    try:
        root = skill_root(target)
        sys.path.insert(0, str(root / "scripts"))
        scaffold = importlib.import_module("scaffold_ai_teammate")
        decisions_file = (args.decisions or target / "first-stage.decisions.json").resolve()
        saved_decisions = scaffold.load_decisions(decisions_file) if decisions_file.is_file() else {}
        route = args.route or saved_decisions.get("projectRoute", "scaffold")
        if route == "existing-audit":
            if args.resume:
                raise ValueError("--resume belongs to the scaffold route; existing-audit uses --apply.")
            if (args.deploy_existing or args.post_e2e) and not args.apply:
                raise ValueError(
                    "--deploy-existing and --post-e2e require the existing-audit --apply route."
                )
            if args.deploy_existing and not args.confirm_existing_template:
                raise ValueError(
                    "--deploy-existing requires --confirm-existing-template."
                )
            audit = root / "scripts" / "audit_existing_autopilot.py"
            command = [
                sys.executable, str(audit), "--target", str(target),
                "--env", str(target / ".env"),
            ]
            if decisions_file.is_file():
                command += ["--decisions", str(decisions_file)]
            if args.apply:
                command += ["--apply"]
                if not args.expected_plan_hash:
                    raise ValueError("--apply for existing-audit requires --expected-plan-hash.")
                command += ["--expected-plan-hash", args.expected_plan_hash]
                if args.allow_managed_overwrite:
                    command.append("--allow-managed-overwrite")
                if args.deploy_existing:
                    command.append("--deploy")
                if args.confirm_existing_template:
                    command.append("--confirm-existing-template")
                if args.post_e2e:
                    command.append("--post-e2e")
                if args.model_version:
                    command += ["--runtime-version", args.model_version]
            else:
                command.append("--check")
                if not args.plan:
                    command.append("--run-baseline-e2e")
                if args.model_version:
                    command += ["--runtime-version", args.model_version]
            result = subprocess.run(command, cwd=target if target.exists() else None, check=False)
            return result.returncode
        decisions = scaffold.load_decisions(decisions_file)
        validate_decisions(decisions)
        decisions.update(
            hosting="foundry-autopilot", runtime="copilot-sdk", goal="d",
            projectRoute="scaffold",
        )
        decisions.setdefault("emailEnabled", True)
        scaffold.build_plan(decisions, target)
        scaffold.communication_style(decisions)
        if args.plan:
            existing_foundry = decisions.get("foundryProject")
            print(json.dumps({"projectRoute": "scaffold",
                              "hosting": "foundry-autopilot", "goal": "d",
                              "infrastructure": (
                                  "existing-foundry-project" if existing_foundry else "new-public"
                              ),
                              "resourceGroup": decisions["resourceGroup"],
                              "foundryProject": existing_foundry,
                              "steps": [(
                                            "reuse-existing-foundry-project"
                                            if existing_foundry else
                                            "provision-new-public-foundry"
                                        ), "discover",
                                        "scaffold", "hub", "publish", "approve/hire",
                                        "instance", "logic-app", "Teams API + Hub acceptance"]}, indent=2))
            return 0

        env_path = target / ".env"
        if not args.resume:
            require_prepared_scaffold_target(target, decisions_file)

        def run(script: str, *arguments: str, cwd: Path = target) -> None:
            env = {**os.environ, **scaffold.load_dotenv(env_path), "PYTHONIOENCODING": "utf-8"}
            executable = shutil.which(script)
            command = ([sys.executable, str(root / "scripts" / script)] if script.endswith(".py")
                       else [executable or script])
            result = subprocess.run([*command, *arguments], cwd=cwd, env=env, check=False)
            if result.returncode:
                raise RuntimeError(f"{script} failed (exit {result.returncode}); first stage is NOT complete.")

        target.mkdir(parents=True, exist_ok=True)
        state_path = target / "first-stage-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
        if not args.resume or not (target / "autopilot-publication.json").is_file():
            if state and not args.resume:
                raise ValueError("A first-stage run exists. Use --resume; do not silently republish.")
            if state.get("status") not in ("scaffolded", "deploying"):
                resource_group = decisions["resourceGroup"]
                group_values = {"AZURE_RESOURCE_GROUP_MODE": resource_group["mode"]}
                if resource_group.get("name"):
                    group_values["AZURE_RESOURCE_GROUP"] = resource_group["name"].strip()
                foundry = decisions.get("foundryProject")
                if foundry:
                    group_values["FOUNDRY_PROJECT_REUSE"] = "true"
                apply_decision_env(env_path, group_values)
                if foundry:
                    run(
                        "discover_foundry_context.py", "--env", str(env_path),
                        "--account", str(foundry["account"]).strip(),
                        "--project", str(foundry["project"]).strip(),
                        "--write", str(env_path),
                    )
                    discovered = scaffold.load_dotenv(env_path)
                    if (
                        discovered.get("AZURE_RESOURCE_GROUP")
                        and discovered["AZURE_RESOURCE_GROUP"] != group_values["AZURE_RESOURCE_GROUP"]
                    ):
                        raise ValueError(
                            "The selected Foundry project belongs to another resource group: "
                            f"{discovered['AZURE_RESOURCE_GROUP']}"
                        )
                    apply_decision_env(env_path, {
                        "AZURE_LOCATION": str(foundry["location"]).strip(),
                        "FOUNDRY_ACCOUNT_NAME": str(foundry["account"]).strip(),
                        "FOUNDRY_PROJECT_NAME": str(foundry["project"]).strip(),
                        "AZURE_AI_ACCOUNT": str(foundry["account"]).strip(),
                        "AZURE_AI_PROJECT": str(foundry["project"]).strip(),
                        "AZURE_OPENAI_RESOURCE_GROUP": resource_group["name"].strip(),
                        "AZURE_OPENAI_ACCOUNT": str(foundry["account"]).strip(),
                    })
                else:
                    run("provision_foundry.py", "--env", str(env_path),
                        "--agent-name", decisions["agentName"], "--execute")
                apply_decision_env(
                    env_path, copilot_model_env(decisions, scaffold.load_dotenv(env_path))
                )
                model_args = [argument for flag, value in (
                    ("--model", args.model), ("--model-version", args.model_version),
                    ("--model-sku", args.model_sku), ("--model-location", args.model_location),
                ) if value for argument in (flag, value)]
                foundation_args = [] if decisions.get("foundryProject") else ["--new-foundation"]
                run("prepare_first_stage.py", "--env", str(env_path), "--execute",
                    *foundation_args, *model_args)
                plan = scaffold.build_plan(decisions, target)
                scaffold.scaffold(plan, scaffold.load_dotenv(env_path), True, decisions, decisions_file.parent)
                scaffold.install_skills(scaffold.skills_root(plan), scaffold.load_dotenv(env_path), env_path)
                write_state(target, "scaffolded")
            write_state(target, "deploying")
            decision_values = scaffold.runtime_settings(scaffold.build_plan(decisions, target), decisions)
            decision_values["WORK_IQ_ACCEPTANCE"] = "true"
            apply_decision_env(env_path, decision_values)
            run("configure_work_iq.py", "--env", str(env_path))
            if scaffold.load_dotenv(env_path).get("WORK_IQ_RUNTIME_TOOLBOX_VERSION"):
                run("configure_work_iq.py", "--env", str(env_path), "--runtime-catalog", "--check-runtime-pin")
            run("provision_foundry_toolbox.py", "--env", str(env_path), "--execute")
            deploy_hub(root, target, scaffold.load_dotenv(env_path))
            profile = decisions.get("profileImage") or {}
            if decisions["imageGenerationEnabled"]:
                run("provision_image_model.py", "--env", str(env_path), "--execute", "--shared-auth")
                if profile.get("mode") == "generate":
                    run(
                        "generate_profile_image.py", "--env", str(env_path),
                        "--prompt-file", str(target / "assets" / "profile-prompt.txt"),
                        "--out", str(target / "assets" / "profile.png"),
                    )
            if profile.get("mode") == "entra":
                source_arguments = (
                    ["--upn", str(profile["upn"]).strip()]
                    if str(profile.get("upn") or "").strip()
                    else []
                )
                run(
                    "fetch_entra_profile_photo.py",
                    "--env", str(env_path),
                    "--out", str(target / "assets" / "profile.png"),
                    *source_arguments,
                )
            # Preflight precedes the build; the generated deploy script also preflights before publish.
            run("publish_foundry_autopilot.py", "--env", str(env_path), "--check")
            run("powershell", "-NoProfile", "-File", str(target / "deploy.ps1"))
            write_state(target, "awaiting-approval-and-hire")
            print("Published request, NOT complete. Verify M365 Type=Agent template, approve, hire in Teams, "
                  "assign Frontier for Autopilot, record autopilot-approval.json, then run --resume.")
            return 2

        evidence = approval(target)
        sys.path.insert(0, str(root.parent / "standard" / "scripts"))
        environment = scaffold.load_dotenv(env_path)
        os.environ.update(environment)
        auth = importlib.import_module("auth_helper")
        graph = auth.get_session("https://graph.microsoft.com/.default")
        response = graph.get(f"https://graph.microsoft.com/beta/users/{evidence['hiredUserId']}", timeout=60)
        response.raise_for_status()
        user = response.json()
        if not user.get("identityParentId") or not user.get("userPrincipalName"):
            raise ValueError("The hired account is not an agent user.")
        if environment.get("WORK_IQ_RUNTIME_TOOLBOX_VERSION"):
            run("configure_work_iq.py", "--env", str(env_path), "--runtime-catalog", "--check-runtime-pin")
        run("provision_foundry_toolbox.py", "--env", str(env_path), "--check")
        run(
            "setup_autopilot_instance.py",
            "--env",
            str(env_path),
            "--hired-user-id",
            evidence["hiredUserId"],
            "--upn",
            user["userPrincipalName"],
            "--execute",
        )
        run("provision_schedule_trigger.py", "--env", str(env_path), "--execute")
        if not environment.get("TEAMS_E2E_GRAPH_CLIENT_ID"):
            raise ValueError(
                "Set TEAMS_E2E_GRAPH_CLIENT_ID to the approved public client "
                "used for owner-only delegated Teams E2E."
            )
        run("check_teams_e2e_consent.py", "--env", str(env_path))
        run("test_first_stage.py", "--env", str(env_path), "--target", str(target), "--execute")
        run("run_regression_tests.py", "--env", str(env_path), "--target", str(target), "--check")
        run("setup_foundry_evaluation.py", "--env", str(env_path), "--check", "--mode", "scheduled")
        write_state(target, "passed")
        print("PASS: Teams API conversations, artifacts and matching Hub logs verified.")
        return 0
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if target.is_dir() and not args.plan:
            state_file = target / "first-stage-state.json"
            previous = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
            write_state(target, previous.get("status", "blocked"), reason=str(exc))
        return 2


def apply_decision_env(path: Path, values: dict[str, str]) -> None:
    """An explicit answer wins over an old scaffold's feature switches, but not its credentials."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    remaining = dict(values)
    output = []
    for line in lines:
        key = line.partition("=")[0].strip()
        if key in values:
            output.append(f"{key}={values[key]}")
            remaining.pop(key, None)
        else:
            output.append(line)
    output.extend(f"{key}={value}" for key, value in remaining.items())
    path.write_text("\n".join(output) + "\n", encoding="utf-8")


def copilot_model_env(decisions: dict, environment: dict[str, str]) -> dict[str, str]:
    model = decisions.get("copilotModel")
    if model is None:
        return {"COPILOT_MODEL_PROVIDER": "azure", "COPILOT_MODEL_ENDPOINT": ""}
    if not isinstance(model, dict):
        raise ValueError("copilotModel must be an object.")
    provider = str(model.get("provider") or "").strip().lower()
    deployment = str(model.get("deployment") or "").strip()
    if provider not in ("azure", "anthropic") or not deployment:
        raise ValueError("copilotModel requires provider (azure or anthropic) and deployment.")
    values = {
        "COPILOT_MODEL_PROVIDER": provider,
        "COPILOT_MODEL_ENDPOINT": "",
        "AUTOPILOT_MODEL_DEPLOYMENT": deployment,
    }
    if provider == "azure":
        values["AZURE_OPENAI_DEPLOYMENT"] = deployment
        values["EVALUATION_JUDGE_DEPLOYMENT"] = deployment
    if provider == "anthropic":
        project_endpoint = (environment.get("FOUNDRY_PROJECT_ENDPOINT") or "").strip()
        parsed = urlsplit(project_endpoint)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("FOUNDRY_PROJECT_ENDPOINT is required for the Anthropic Foundry endpoint.")
        values["COPILOT_MODEL_ENDPOINT"] = f"{parsed.scheme}://{parsed.netloc}/anthropic"
    return values


def deploy_hub(root: Path, target: Path, env: dict[str, str]) -> None:
    """Reuse the same connection/predeploy path as self-hosting without deploying a self-host."""
    deploy = importlib.import_module("deploy_ai_teammate")
    app = target / "evaluation-app"
    deploy.write_evaluation_app_env(target, env)

    def execute(command: tuple[str, ...], name: str, cwd: Path) -> None:
        ok, output = deploy.run(list(command), cwd, name, env)
        print(output)
        if not ok:
            raise RuntimeError(f"{name} failed; Hub is not deployed.")

    if not (app / "node_modules").is_dir():
        execute(("npm", "install"), "Hub dependencies", app)
    if not env.get("PP_AUTH_ACCOUNT") or not env.get("PP_AUTH_EDGE_PROFILE"):
        raise ValueError("Code Apps authentication needs the approved account/Edge profile preferences.")
    execute((sys.executable, str(root.parent / "code-apps" / "scripts" / "setup_code_app_auth.py"),
             "--account", env["PP_AUTH_ACCOUNT"], "--edge-profile", env["PP_AUTH_EDGE_PROFILE"],
             "--approve-interactive"), "Hub authentication cache", app)
    execute((sys.executable, str(root / "scripts" / "setup_evaluation_dataverse.py"),
             "--env", str(target / ".env")), "Hub schema", target)
    if not (app / "power.config.json").is_file():
        execute(("npx", "pa", "app", "init", "--environment-id", env["ENV_ID"],
                 "--display-name", deploy._evaluation_app_display_name(env), "--app-type", "CodeApp", "--non-interactive"),
                "Hub initialization", app)
    config_file = app / "power.config.json"
    config = json.loads(config_file.read_text(encoding="utf-8"))
    if config.get("environmentId") != env["ENV_ID"]:
        raise ValueError("Hub power.config.json belongs to another Power Platform environment.")
    ok, output = deploy.run(["npx", "pa", "app", "list", "--json", "--non-interactive"], app, "Hub inventory", env)
    if not ok:
        raise RuntimeError("Cannot inventory Code Apps; refusing to create a duplicate Hub.")
    existing = select_hub(json.loads(output), deploy._evaluation_app_display_name(env), env.get("EVALUATION_APP_ID", ""))
    if existing:
        config["appId"] = existing
        config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    execute((sys.executable, str(root.parent / "code-apps" / "scripts" / "setup_connection_reference.py"),
             "--write-env", str(target / ".env")), "Hub connection", app)
    env.update(deploy.load_dotenv(target / ".env"))
    for step in deploy.build_post_connection_steps(target, env, root):
        execute(step.command, step.name, step.cwd)


def select_hub(payload: object, display_name: str, pinned_id: str) -> str:
    if isinstance(payload, dict):
        if payload.get("success") is False:
            raise ValueError(
                f"Code Apps inventory reported failure: {payload.get('errorMessage') or 'unknown error'}"
            )
        payload = payload.get("apps", payload.get("value", payload.get("items")))
    if not isinstance(payload, list):
        raise ValueError("Unrecognized Code Apps inventory JSON; verify existing Hub configuration before deployment.")
    matches = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("Invalid Code Apps inventory record.")
        properties = item.get("properties") or item
        name = properties.get("displayName")
        if not name and isinstance(item.get("appId"), str):
            name = item.get("name")
        identifier = item.get("appId") or item.get("name")
        if not isinstance(name, str) or not isinstance(identifier, str):
            raise ValueError("Code Apps inventory must expose displayName and appId/name; refusing an ambiguous inventory.")
        if (pinned_id and identifier == pinned_id) or (not pinned_id and name == display_name):
            matches.append(identifier)
    if len(matches) > 1 or (pinned_id and not matches):
        raise ValueError("Existing Hub is ambiguous or the pinned app ID is not in this environment.")
    return matches[0] if matches else ""


if __name__ == "__main__":
    raise SystemExit(main())
