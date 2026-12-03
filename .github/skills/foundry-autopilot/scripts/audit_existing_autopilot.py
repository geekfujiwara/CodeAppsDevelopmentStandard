#!/usr/bin/env python3
"""Audit, plan and safely upgrade an existing Foundry Autopilot project."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass


def root_from_target(target: Path) -> Path:
    local = target / "first-stage.local.json"
    if local.is_file():
        value = json.loads(local.read_text(encoding="utf-8-sig")).get("skillRoot")
        if isinstance(value, str):
            candidate = Path(value)
            if (candidate / "scripts" / "scaffold_ai_teammate.py").is_file():
                return candidate
    return Path(__file__).resolve().parents[1]


def load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    return value


def comparable_bytes(path: Path, data: bytes) -> bytes:
    if path.suffix.lower() in {".py", ".json", ".md", ".txt", ".yml", ".yaml", ".ps1"}:
        return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return data


def content_hash(path: Path, data: bytes) -> str:
    return hashlib.sha256(comparable_bytes(path, data)).hexdigest()


def file_hash(path: Path) -> str:
    return content_hash(path, path.read_bytes()) if path.is_file() else ""


def stable_hash(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def load_context(target: Path, env_path: Path, decisions_path: Path | None, scaffold) -> tuple[dict, dict, dict, Path]:
    env = {**os.environ, **scaffold.load_dotenv(env_path)}
    decisions_file = decisions_path or target / "first-stage.decisions.json"
    decisions = scaffold.load_decisions(decisions_file) if decisions_file.is_file() else {}
    plan = load_json(target / "scaffold-plan.json")
    variables = {
        **env,
        **scaffold.policy_variables(decisions),
        "AGENT_NAME": env.get("AGENT_NAME") or str(plan.get("agentName") or ""),
        "AGENT_DISPLAY_NAME": (
            env.get("AGENT_DISPLAY_NAME") or str(plan.get("displayName") or "")
        ),
        "AGENT_NAMESPACE": str(plan.get("namespace") or env.get("AGENT_NAMESPACE") or ""),
        "AGENT_ROLE": str(decisions.get("role") or plan.get("role") or "同僚エージェント"),
        "AGENT_PERSONALITY": str(
            decisions.get("personality") or plan.get("personality") or "誠実で頼れる態度で対応します"
        ),
        "IMPLEMENTATION_MODE": str(plan.get("implementationMode") or "full"),
        "AGENT_HOSTING": "foundry-autopilot",
        "FEATURE_BLOCKS": ",".join(plan.get("blocks") or scaffold.ALL_BLOCKS),
    }
    package_dir = scaffold.resolve_package_dir(target)
    return env, decisions, variables, package_dir


def managed_pairs(target: Path, package_dir: Path, root: Path, variables: dict, scaffold) -> dict[str, dict]:
    manifest = scaffold.capability_manifest(root)
    template_root = root / "templates" / "foundry-autopilot"
    pairs: dict[str, dict] = {}
    for name in manifest["managedPackageFiles"]:
        source = template_root / "__PKG__" / name
        destination = package_dir / name
        content = scaffold.TOKEN_PATTERN.sub(
            lambda match: str(variables.get(match.group(1), match.group(0))),
            source.read_text(encoding="utf-8"),
        ).encode()
        pairs[destination.relative_to(target).as_posix()] = {
            "source": source, "destination": destination, "content": content,
        }
    for name in manifest["managedTargetScripts"]:
        source = root / "scripts" / name
        destination = target / "scripts" / name
        pairs[destination.relative_to(target).as_posix()] = {
            "source": source, "destination": destination, "content": source.read_bytes(),
        }
    extra_pairs = (
        (
            root / "templates" / "regression" / "first-stage.json",
            target / "regression" / "first-stage.json",
        ),
        (
            template_root / scaffold.CAPABILITY_MANIFEST,
            target / "regression" / "foundry-autopilot-capability-manifest.json",
        ),
    )
    for source, destination in extra_pairs:
        pairs[destination.relative_to(target).as_posix()] = {
            "source": source, "destination": destination, "content": source.read_bytes(),
        }
    return pairs


def audit_static(
    target: Path, env: dict, variables: dict, package_dir: Path, root: Path, scaffold,
) -> dict:
    manifest = scaffold.capability_manifest(root)
    pairs = managed_pairs(target, package_dir, root, variables, scaffold)
    previous = load_json(target / scaffold.MANAGED_FILE_MANIFEST).get("files") or {}
    actions: list[dict] = []
    conflicts: list[str] = []
    for relative, pair in sorted(pairs.items()):
        destination = pair["destination"]
        current = destination.read_bytes() if destination.is_file() else b""
        expected = pair["content"]
        if comparable_bytes(destination, current) == comparable_bytes(destination, expected):
            continue
        current_hash = file_hash(destination)
        action = {
            "path": relative,
            "kind": "add" if not destination.exists() else "update",
            "safe": not destination.exists() or previous.get(relative) == current_hash,
            "currentHash": current_hash,
            "expectedHash": content_hash(destination, expected),
        }
        actions.append(action)
        if not action["safe"]:
            conflicts.append(relative)

    requirements_path = package_dir / "requirements.txt"
    requirement_text = requirements_path.read_text(encoding="utf-8") if requirements_path.is_file() else ""
    package_lines = [
        line for line in requirement_text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    missing_packages = [
        requirement for requirement in manifest["requiredPackages"]
        if requirement not in package_lines
    ]

    skills_root = package_dir / "skills"
    missing_skills = [
        name for name in manifest["canonicalSkills"]
        if not (skills_root / name / "SKILL.md").is_file()
    ]
    installed_skill_count = sum(
        1 for path in skills_root.glob("*/SKILL.md") if path.is_file()
    )

    tooling = load_json(package_dir / "ToolingManifest.json")
    actual_work_iq: list[str] = []
    for server in tooling.get("mcpServers") or []:
        if isinstance(server, dict) and server.get("mcpServerName") == "workiq":
            actual_work_iq = sorted(str(item) for item in (server.get("allowedTools") or []))
            break
    missing_work_iq = sorted(set(manifest["requiredWorkIqTools"]) - set(actual_work_iq))

    cases_path = target / "regression" / "first-stage.json"
    cases = load_json(cases_path).get("cases") or []
    case_ids = {
        str(case.get("id")) for case in cases if isinstance(case, dict) and case.get("id")
    }
    missing_cases = sorted(set(manifest["requiredAcceptanceCases"]) - case_ids)

    prompt_path = package_dir / "prompts" / "system.md"
    prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
    prompt_marker_missing = manifest["managedPromptMarker"] not in prompt
    missing_env = [
        key for key in (
            "AGENT_NAME", "DATAVERSE_URL", "PUBLISHER_PREFIX",
            "FOUNDRY_PROJECT_ENDPOINT", "WORK_IQ_RUNTIME_TOOLBOX_VERSION",
        ) if not env.get(key)
    ]

    capability_checks = {
        "managed-code": not actions,
        "canonical-skills": not missing_skills,
        "installed-skill-catalog": installed_skill_count >= manifest["minimumInstalledSkills"],
        "runtime-packages": not missing_packages,
        "work-iq-13-tools": not missing_work_iq,
        "first-stage-cases": not missing_cases,
        "managed-prompt": not prompt_marker_missing,
        "deployment-environment": not missing_env,
    }
    if not all(capability_checks.values()):
        status = "gaps-found"
    else:
        status = "ready"
    return {
        "status": status,
        "capabilityChecks": capability_checks,
        "actions": actions,
        "conflicts": conflicts,
        "missingPackages": missing_packages,
        "missingSkills": missing_skills,
        "installedSkillCount": installed_skill_count,
        "minimumInstalledSkills": manifest["minimumInstalledSkills"],
        "missingWorkIqTools": missing_work_iq,
        "missingAcceptanceCases": missing_cases,
        "promptMarkerMissing": prompt_marker_missing,
        "missingEnvironment": missing_env,
    }


def build_plan(static: dict, baseline: dict | None, target: Path) -> dict:
    plan_body = {
        "route": "existing-audit",
        "target": str(target.resolve()),
        "static": static,
        "baselineE2E": baseline or {"measured": False, "status": "unmeasured"},
    }
    digest = stable_hash(plan_body)
    return {**plan_body, "planHash": digest}


def run_e2e(target: Path, env_path: Path, root: Path, runtime_version: str = "") -> dict:
    script = target / "scripts" / "test_first_stage.py"
    if not script.is_file():
        script = root / "scripts" / "test_first_stage.py"
    command = [
        sys.executable, str(script), "--target", str(target), "--env", str(env_path), "--execute",
    ]
    if runtime_version.strip():
        command += ["--runtime-version", runtime_version.strip()]
    result = subprocess.run(
        command, cwd=target, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False,
    )
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    report_path = target / "regression" / "first-stage-results.json"
    report = load_json(report_path)
    return {
        "measured": True,
        "status": "passed" if result.returncode == 0 else "failed",
        "returnCode": result.returncode,
        "report": str(report_path),
        "reportRunId": report.get("runId", ""),
        "outputTail": output[-4_000:],
    }


def write_report(target: Path, plan: dict) -> Path:
    path = target / "regression" / "existing-autopilot-audit.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def backup_file(target: Path, path: Path, backup_root: Path) -> None:
    if not path.is_file():
        return
    relative = path.relative_to(target)
    destination = backup_root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)


def ensure_requirement_lines(path: Path, required: list[str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    present = {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}
    missing = [line for line in required if line not in present]
    if missing:
        lines.extend(missing)
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")


def apply_plan(
    target: Path, env_path: Path, root: Path, scaffold, plan: dict,
    *, allow_managed_overwrite: bool, decisions_path: Path | None,
) -> dict:
    env, _decisions, variables, package_dir = load_context(
        target, env_path, decisions_path, scaffold
    )
    if not plan.get("baselineE2E", {}).get("measured"):
        raise ValueError("Run and record the baseline Teams E2E before applying existing-project gaps.")
    if plan["static"]["conflicts"] and not allow_managed_overwrite:
        raise ValueError(
            "Managed files were customized without a scaffold baseline. Re-review the plan and pass "
            "--allow-managed-overwrite only for the listed files."
        )
    backup_root = (
        target / "regression" / "existing-autopilot-backups"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    )
    previous_manifest = load_json(target / scaffold.MANAGED_FILE_MANIFEST).get("files") or {}
    pairs = managed_pairs(target, package_dir, root, variables, scaffold)
    changed: list[str] = []
    for relative, pair in sorted(pairs.items()):
        destination = pair["destination"]
        expected = pair["content"]
        if (
            destination.is_file()
            and comparable_bytes(destination, destination.read_bytes())
            == comparable_bytes(destination, expected)
        ):
            continue
        current_hash = file_hash(destination)
        safe = not destination.exists() or previous_manifest.get(relative) == current_hash
        if not safe and not allow_managed_overwrite:
            continue
        if destination.exists():
            backup_file(target, destination, backup_root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(expected)
        changed.append(relative)

    manifest = scaffold.capability_manifest(root)
    requirements_path = package_dir / "requirements.txt"
    before_requirements = (
        requirements_path.read_bytes() if requirements_path.is_file() else b""
    )
    ensure_requirement_lines(requirements_path, manifest["requiredPackages"])
    if requirements_path.is_file() and requirements_path.read_bytes() != before_requirements:
        if before_requirements:
            backup = backup_root / requirements_path.relative_to(target)
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(before_requirements)
    prompt_path = package_dir / "prompts" / "system.md"
    if prompt_path.is_file():
        prompt = prompt_path.read_text(encoding="utf-8")
        if manifest["managedPromptMarker"] not in prompt:
            backup_file(target, prompt_path, backup_root)
            prompt_path.write_text(
                prompt.rstrip() + "\n" + manifest["managedPromptSection"].rstrip() + "\n",
                encoding="utf-8",
            )
    elif not prompt_path.exists():
        prompt_template = root / "templates" / "foundry-autopilot" / "prompts" / "system.template.md"
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt = scaffold.TOKEN_PATTERN.sub(
            lambda match: str(variables.get(match.group(1), match.group(0))),
            prompt_template.read_text(encoding="utf-8"),
        )
        prompt_path.write_text(prompt, encoding="utf-8", newline="\n")

    host = package_dir / "host_agent_server.py"
    backup_file(target, host, backup_root)
    patches = (
        ("acknowledgement", scaffold.patch_acknowledgement(host)),
        ("welcome", scaffold.patch_welcome(host)),
        ("Work IQ context", scaffold.patch_work_iq_context(host)),
        ("turn handling", scaffold.patch_turn_handling(host)),
        ("schedule routes", scaffold.patch_schedule_routes(host)),
        ("silent email", scaffold.patch_silent_email(host)),
    )
    failed_patches = [name for name, success in patches if not success]
    if failed_patches:
        raise ValueError(
            "The existing quickstart changed at an unsupported anchor: " + ", ".join(failed_patches)
        )

    missing_skills = plan["static"]["missingSkills"]
    catalog_gap = (
        plan["static"]["installedSkillCount"]
        < plan["static"]["minimumInstalledSkills"]
    )
    if missing_skills or catalog_gap:
        if catalog_gap and not missing_skills and not allow_managed_overwrite:
            raise ValueError(
                "The installed Skill catalog is below the scaffolded minimum. Review the gap and "
                "use --allow-managed-overwrite for the managed catalog replacement."
            )
        if catalog_gap and not missing_skills:
            skills_backup = backup_root / (package_dir / "skills").relative_to(target)
            if (package_dir / "skills").is_dir():
                shutil.copytree(package_dir / "skills", skills_backup, dirs_exist_ok=True)
        install_command = [
            sys.executable, str(root / "scripts" / "install_agent_skills.py"),
            "--target", str(package_dir), "--env", str(env_path),
        ]
        for name in missing_skills:
            install_command += ["--only", name]
        install = subprocess.run(
            install_command,
            cwd=target, capture_output=True, text=True, encoding="utf-8",
            errors="replace", check=False, env={**os.environ, **env},
        )
        if install.returncode != 0:
            raise ValueError(
                "Agent Skills could not be installed: "
                + ((install.stderr or install.stdout).strip() or "unknown error")
            )

    hashes = {
        path.relative_to(target).as_posix(): file_hash(path)
        for path in [pair["destination"] for pair in pairs.values()]
        if path.is_file()
    }
    (target / scaffold.MANAGED_FILE_MANIFEST).write_text(
        json.dumps({
            "version": 1, "projectRoute": "existing-audit",
            "hosting": "foundry-autopilot", "files": hashes,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    static = audit_static(target, env, variables, package_dir, root, scaffold)
    return {
        "changed": changed,
        "backupRoot": str(backup_root) if backup_root.exists() else "",
        "postApply": static,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path("."))
    parser.add_argument("--env", type=Path)
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--check", action="store_true", help="Write the audit plan without changing files.")
    parser.add_argument("--run-baseline-e2e", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-hash")
    parser.add_argument("--allow-managed-overwrite", action="store_true")
    parser.add_argument("--deploy", action="store_true", help="Build and container-only publish the updated existing template.")
    parser.add_argument("--confirm-existing-template", action="store_true")
    parser.add_argument("--post-e2e", action="store_true")
    parser.add_argument("--runtime-version")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    target = args.target.resolve()
    env_path = (args.env or target / ".env").resolve()
    report_path = target / "regression" / "existing-autopilot-audit.json"
    try:
        root = root_from_target(target)
        sys.path.insert(0, str(root / "scripts"))
        import scaffold_ai_teammate as scaffold

        if args.deploy and not args.confirm_existing_template:
            raise ValueError(
                "--deploy is container-only and requires a verified existing Agent template; "
                "pass --confirm-existing-template."
            )
        env, _decisions, variables, package_dir = load_context(
            target, env_path, args.decisions, scaffold
        )
        static = audit_static(target, env, variables, package_dir, root, scaffold)
        previous_report = load_json(report_path)
        baseline = run_e2e(
            target, env_path, root, args.runtime_version or ""
        ) if args.run_baseline_e2e else (
            previous_report.get("baselineE2E") if args.apply else None
        )
        plan = build_plan(static, baseline, target)
        path = write_report(target, plan)
        print(json.dumps({
            "report": str(path),
            "status": static["status"],
            "planHash": plan["planHash"],
            "actions": len(static["actions"]),
            "conflicts": static["conflicts"],
            "baselineE2E": plan["baselineE2E"],
        }, ensure_ascii=False, indent=2))
        if args.check or not args.apply:
            return 0 if static["status"] == "ready" and (
                not args.run_baseline_e2e or baseline.get("status") == "passed"
            ) else 2
        if not args.expected_plan_hash or args.expected_plan_hash != plan["planHash"]:
            raise ValueError("Apply requires the exact --expected-plan-hash from the audit plan.")
        applied = apply_plan(
            target, env_path, root, scaffold, plan,
            allow_managed_overwrite=args.allow_managed_overwrite,
            decisions_path=args.decisions,
        )
        final = {**plan, "applied": applied, "appliedAt": datetime.now(timezone.utc).isoformat()}
        write_report(target, final)
        if applied["postApply"]["status"] != "ready":
            raise ValueError("Managed overlay was applied but the post-apply capability audit is still incomplete.")
        if args.deploy:
            deploy = target / "deploy.ps1"
            if not deploy.is_file():
                raise ValueError("deploy.ps1 is missing; the existing project has no verified container-only path.")
            result = subprocess.run(
                [
                    "powershell", "-NoProfile", "-File", str(deploy),
                    "-ContainerOnly", "-ConfirmExistingTemplate",
                ],
                cwd=target, check=False, env={**os.environ, **env},
            )
            if result.returncode != 0:
                raise ValueError("Existing Autopilot container-only deployment failed.")
            if args.post_e2e:
                final["postDeployE2E"] = run_e2e(
                    target, env_path, root, args.runtime_version or ""
                )
                if final["postDeployE2E"]["status"] != "passed":
                    write_report(target, final)
                    return 2
        write_report(target, final)
        print(json.dumps({"status": "applied", **applied}, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        if target.is_dir():
            failure = {
                "route": "existing-audit", "status": "blocked",
                "error": str(error), "at": datetime.now(timezone.utc).isoformat(),
            }
            write_report(target, failure)
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
