#!/usr/bin/env python3
"""Audit, plan and safely upgrade an existing Foundry Autopilot project."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass


def root_from_target(target: Path) -> Path:
    candidates: list[Path] = []
    configured = (os.environ.get("FOUNDRY_AUTOPILOT_SKILL_ROOT") or "").strip()
    if configured:
        candidates.append(Path(configured))
    local = target / "first-stage.local.json"
    if local.is_file():
        value = json.loads(local.read_text(encoding="utf-8-sig")).get("skillRoot")
        if isinstance(value, str):
            candidates.append(Path(value))
    candidates.append(Path(__file__).resolve().parents[1])
    candidates.append(target / ".github" / "skills" / "foundry-autopilot")
    for parent in (target, *target.parents):
        candidates.append(parent / ".github" / "skills" / "foundry-autopilot")
    for candidate in candidates:
        if (candidate / "scripts" / "scaffold_ai_teammate.py").is_file():
            return candidate
    raise ValueError(
        "Foundry Autopilot skill root is unavailable. Set "
        "FOUNDRY_AUTOPILOT_SKILL_ROOT or run from a checkout with the skill."
    )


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
    # Managed file rendering and plan hashes are bound to the target's explicit .env,
    # never to incidental CI/workstation variables. Child processes still receive the
    # inherited environment in addition to these target values.
    env = scaffold.load_dotenv(env_path)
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
        source_data = source.read_bytes()
        content = source_data
        merge_safe: bool | None = None
        if source.suffix.lower() in {".py", ".md", ".txt"}:
            content = scaffold.TOKEN_PATTERN.sub(
                lambda match: str(variables.get(match.group(1), match.group(0))),
                source_data.decode("utf-8"),
            ).encode()
        if name == "ToolingManifest.json":
            content, merge_safe = merge_tooling_manifest(
                destination.read_bytes() if destination.is_file() else b"",
                source_data,
            )
        pairs[destination.relative_to(target).as_posix()] = {
            "source": source, "destination": destination, "content": content,
            "mergeSafe": merge_safe,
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
            root / "templates" / "regression" / "scenarios.json",
            target / "regression" / "scenarios.json",
        ),
        (
            template_root / scaffold.CAPABILITY_MANIFEST,
            target / "regression" / "foundry-autopilot-capability-manifest.json",
        ),
        (
            root / "templates" / "incident-automation" / "app-insights-incidents.yml",
            target / ".github" / "workflows" / "app-insights-incidents.yml",
        ),
        (
            root
            / "templates"
            / "incident-automation"
            / "app-insights-incident-policy.json",
            target / ".github" / "app-insights-incident-policy.json",
        ),
    )
    for source, destination in extra_pairs:
        pairs[destination.relative_to(target).as_posix()] = {
            "source": source, "destination": destination, "content": source.read_bytes(),
        }
    requirements_path = package_dir / "requirements.txt"
    current_requirements = (
        requirements_path.read_bytes() if requirements_path.is_file() else b""
    )
    expected_requirements, requirements_safe = reconcile_requirements(
        current_requirements, manifest["requiredPackages"]
    )
    pairs[requirements_path.relative_to(target).as_posix()] = {
        "source": requirements_path,
        "destination": requirements_path,
        "content": expected_requirements,
        "mergeSafe": requirements_safe,
    }
    dockerfile = package_dir / "foundry-infra" / "Dockerfile"
    original_dockerfile = dockerfile.read_bytes() if dockerfile.is_file() else b""
    docker_pair = {
        "source": dockerfile, "destination": dockerfile,
        "content": original_dockerfile, "mergeSafe": True,
    }
    try:
        docker_text = original_dockerfile.decode("utf-8-sig").replace("\r\n", "\n")
        patched_dockerfile = scaffold.reconcile_overlay_dockerfile(docker_text, package_dir.name)
        if patched_dockerfile != docker_text:
            docker_pair["content"] = patched_dockerfile.encode("utf-8")
    except ValueError as error:
        docker_pair["previewError"] = str(error)
    pairs[dockerfile.relative_to(target).as_posix()] = docker_pair
    host_path = package_dir / "host_agent_server.py"
    host_pair = {
        "source": host_path,
        "destination": host_path,
        "mergeSafe": False,
    }
    try:
        host_pair["content"] = preview_host_file(host_path, scaffold)
    except ValueError as error:
        host_pair["content"] = host_path.read_bytes() if host_path.is_file() else b""
        host_pair["previewError"] = str(error)
    pairs[host_path.relative_to(target).as_posix()] = host_pair
    trace_path = package_dir / "request_correlation.py"
    trace_pair = {"source": trace_path, "destination": trace_path, "mergeSafe": False}
    original_trace = trace_path.read_bytes() if trace_path.is_file() else b""
    try:
        trace_text = original_trace.decode("utf-8").replace("\r\n", "\n")
        patched_trace = scaffold.guard_daily_report_trace(trace_text)
        trace_pair["content"] = original_trace if patched_trace == trace_text else patched_trace.encode("utf-8")
    except ValueError as error:
        trace_pair["content"] = original_trace
        trace_pair["previewError"] = str(error)
    pairs[trace_path.relative_to(target).as_posix()] = trace_pair
    prompt_path = package_dir / "prompts" / "system.md"
    current_prompt = prompt_path.read_bytes() if prompt_path.is_file() else b""
    merged_prompt, prompt_merge_safe = merge_managed_prompt_status(
        current_prompt, manifest
    )
    pairs[prompt_path.relative_to(target).as_posix()] = {
        "source": prompt_path,
        "destination": prompt_path,
        "content": merged_prompt,
        "mergeSafe": prompt_merge_safe,
    }
    deploy_path = target / "deploy.ps1"
    reuse_existing = (
        str(variables.get("FOUNDRY_PROJECT_REUSE") or "").lower() == "true"
    )
    pairs["deploy.ps1"] = {
        "source": deploy_path,
        "destination": deploy_path,
        "content": scaffold.deploy_script_content(
            package_dir, reuse_existing_foundry=reuse_existing
        ).encode(),
        "mergeSafe": False,
    }
    local_path = target / "first-stage.local.json"
    local_values = load_json(local_path)
    local_values["skillRoot"] = str(root.resolve())
    pairs[local_path.relative_to(target).as_posix()] = {
        "source": local_path,
        "destination": local_path,
        "content": json.dumps(
            local_values, ensure_ascii=False, indent=2
        ).encode() + b"\n",
        "mergeSafe": True,
    }
    return pairs


def merge_tooling_manifest(current: bytes, managed: bytes) -> tuple[bytes, bool]:
    desired = json.loads(managed.decode("utf-8-sig"))
    if not current:
        return managed, True
    existing = json.loads(current.decode("utf-8-sig"))
    if not isinstance(existing, dict):
        raise ValueError("Existing ToolingManifest.json is not a JSON object.")
    existing_servers = existing.get("mcpServers")
    if not isinstance(existing_servers, list):
        existing_servers = []
    desired_servers = desired.get("mcpServers") or []
    desired_by_name = {
        str(item.get("mcpServerName")): item
        for item in desired_servers
        if isinstance(item, dict) and item.get("mcpServerName")
    }
    merge_safe = True
    changed = False
    merged_servers = list(existing_servers)
    indexes = {
        str(item.get("mcpServerName")): index
        for index, item in enumerate(merged_servers)
        if isinstance(item, dict) and item.get("mcpServerName")
    }
    for name, item in desired_by_name.items():
        index = indexes.get(name)
        if index is None:
            merged_servers.append(item)
            indexes[name] = len(merged_servers) - 1
            changed = True
            continue
        previous = merged_servers[index]
        if previous != item:
            # Preserve all custom additions outside this managed server, but replacing
            # a same-name managed server requires the caller's overwrite approval.
            merge_safe = False
            merged_servers[index] = item
            changed = True
    if not changed:
        return current, True
    merged = dict(existing)
    merged["mcpServers"] = merged_servers
    return (
        json.dumps(merged, ensure_ascii=False, indent=2).encode() + b"\n",
        merge_safe,
    )


def distribution_name(requirement: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9_.-]+)", requirement)
    return re.sub(r"[-_.]+", "-", match.group(1)).casefold() if match else ""


def reconcile_requirements(current: bytes, required: list[str]) -> tuple[bytes, bool]:
    lines = current.decode("utf-8-sig").splitlines() if current else []
    by_name: dict[str, list[int]] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        name = distribution_name(stripped)
        if name:
            by_name.setdefault(name, []).append(index)
    merge_safe = True
    changed = False
    for requirement in required:
        name = distribution_name(requirement)
        indexes = by_name.get(name) or []
        if not indexes:
            lines.append(requirement)
            by_name[name] = [len(lines) - 1]
            changed = True
            continue
        if len(indexes) == 1 and lines[indexes[0]].strip() == requirement:
            continue
        merge_safe = False
        lines[indexes[0]] = requirement
        for index in reversed(indexes[1:]):
            lines.pop(index)
            changed = True
        changed = True
    if not changed:
        return current, True
    return ("\n".join(lines).rstrip() + "\n").encode(), merge_safe


def merge_managed_prompt(current: bytes, manifest: dict) -> bytes:
    return merge_managed_prompt_status(current, manifest)[0]


def merge_managed_prompt_status(current: bytes, manifest: dict) -> tuple[bytes, bool]:
    text = current.decode("utf-8-sig") if current else ""
    marker = str(manifest["managedPromptMarker"])
    end_marker = "<!-- /foundry-autopilot-managed-capabilities -->"
    section = str(manifest["managedPromptSection"]).strip()
    if end_marker in section:
        managed = section
    else:
        managed = section.rstrip() + "\n" + end_marker
    if marker not in text:
        prefix = text.rstrip()
        return (
            prefix + ("\n\n" if prefix else "") + managed + "\n"
        ).encode(), True
    prefix, tail = text.split(marker, 1)
    prefix = prefix.rstrip()
    if end_marker not in tail:
        return (
            prefix + ("\n\n" if prefix else "") + managed + "\n"
        ).encode(), False
    suffix = tail.split(end_marker, 1)[1].lstrip("\r\n")
    return (
        prefix
        + ("\n\n" if prefix else "")
        + managed
        + ("\n" + suffix if suffix else "\n")
    ).encode(), True


def preview_host_file(host: Path, scaffold) -> bytes:
    if not host.is_file():
        raise ValueError("Existing quickstart host_agent_server.py is missing.")
    with tempfile.TemporaryDirectory() as temporary:
        preview = Path(temporary) / host.name
        shutil.copy2(host, preview)
        patches = (
            scaffold.patch_acknowledgement(preview),
            scaffold.patch_welcome(preview),
            scaffold.patch_mention_gate(preview),
            scaffold.patch_work_iq_context(preview),
            scaffold.patch_turn_handling(preview),
            scaffold.patch_schedule_routes(preview),
            scaffold.patch_silent_email(preview),
        )
        if not all(patches):
            raise ValueError(
                "The existing quickstart changed at an unsupported host patch anchor."
            )
        if not scaffold.validate_host_patches(preview):
            raise ValueError(
                "The host patch preview is not a syntactically verified Autopilot host."
            )
        return preview.read_bytes()


def audit_static(
    target: Path, env: dict, variables: dict, package_dir: Path, root: Path, scaffold,
    decisions: dict | None = None,
    decisions_path: Path | None = None,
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
        if pair.get("previewError"):
            action = {
                "path": relative,
                "kind": "unsupported-preview",
                "safe": False,
                "currentHash": file_hash(destination) if destination.is_file() else "",
                "expectedHash": "preview-error",
                "error": pair["previewError"],
            }
            actions.append(action)
            conflicts.append(relative)
            continue
        if comparable_bytes(destination, current) == comparable_bytes(destination, expected):
            continue
        current_hash = file_hash(destination)
        action = {
            "path": relative,
            "kind": (
                "add" if not destination.exists()
                else "merge" if pair.get("mergeSafe") is True
                else "update"
            ),
            "safe": (
                not destination.exists()
                or previous.get(relative) == current_hash
                or pair.get("mergeSafe") is True
            ),
            "currentHash": current_hash,
            "expectedHash": content_hash(destination, expected),
        }
        actions.append(action)
        if not action["safe"]:
            conflicts.append(relative)

    requirements_path = package_dir / "requirements.txt"
    requirements_data = requirements_path.read_bytes() if requirements_path.is_file() else b""
    expected_requirements, requirements_safe = reconcile_requirements(
        requirements_data, manifest["requiredPackages"]
    )
    present_requirement_lines = requirements_data.decode("utf-8-sig").splitlines()
    missing_packages = [
        requirement for requirement in manifest["requiredPackages"]
        if requirement not in present_requirement_lines
    ]
    requirements_changes = expected_requirements != requirements_data

    skills_root = package_dir / "skills"
    missing_skills = [
        name for name in manifest["canonicalSkills"]
        if not (skills_root / name / "SKILL.md").is_file()
    ]
    installed_skill_count = sum(
        1 for path in skills_root.glob("*/SKILL.md") if path.is_file()
    )
    skills_source = root / "templates" / "foundry-autopilot" / "agent-skills"
    skill_drift: list[str] = []
    import install_agent_skills as skill_installer

    for name in manifest["canonicalSkills"]:
        complete = skills_source / name / "SKILL.md"
        skill_target = skills_root / name / "SKILL.md"
        overlay = skills_source / "overlays" / f"{name}.md"
        if complete.is_file():
            if skill_installer.tree_hash(skills_root / name) != skill_installer.tree_hash(
                complete.parent
            ):
                skill_drift.append(name)
        elif overlay.is_file() and skill_target.is_file():
            actual = skill_target.read_text(encoding="utf-8-sig")
            part = actual.partition(skill_installer.OVERLAY_MARKER)[2].strip().encode()
            expected = overlay.read_text(encoding="utf-8-sig").strip().encode()
            if not actual or hashlib.sha256(part).hexdigest() != hashlib.sha256(expected).hexdigest():
                skill_drift.append(name)
        elif overlay.is_file():
            skill_drift.append(name)
    skill_state_missing = not (skills_root / skill_installer.STATE_FILE).is_file()
    for name in sorted(set(missing_skills) | set(skill_drift)):
        directory = skills_root / name
        if directory.exists():
            conflicts.append(directory.relative_to(target).as_posix())
    if skill_state_missing and installed_skill_count:
        conflicts.append(skills_root.relative_to(target).as_posix())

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
    scenario_path = target / "regression" / "scenarios.json"
    scenarios = load_json(scenario_path).get("scenarios") or []
    scenario_ids = {
        str(item.get("id"))
        for item in scenarios
        if isinstance(item, dict) and item.get("id")
    }
    missing_scenarios = sorted(
        set(manifest["requiredScenarios"]) - scenario_ids
    )
    profile = (decisions or {}).get("profileImage") or {}
    if isinstance(profile, str):
        profile = {"mode": "file", "path": profile}
    if not isinstance(profile, dict):
        profile = {"mode": "invalid"}
    source_hash = ""
    mode = str(profile.get("mode") or "").strip()
    if mode == "file":
        source = Path(str(profile.get("path") or ""))
        source = (
            source
            if source.is_absolute()
            else (decisions_path.parent if decisions_path else target) / source
        )
        if source.is_file():
            source_hash = file_hash(source)
    profile_asset = target / "assets" / "profile.png"
    approval = load_json(target / "autopilot-approval.json")
    approved_user_id = str(approval.get("hiredUserId") or "")
    configured_user_id = str(env.get("AGENTIC_USER_ID") or "")
    configured_upn = str(env.get("AGENT_UPN") or "")
    configured_parent = str(env.get("AGENT_INSTANCE_APP_ID") or "")
    configured_display = str(env.get("AGENT_DISPLAY_NAME") or "").strip()
    identity_contract_valid = bool(
        approved_user_id
        and configured_user_id
        and configured_upn
        and configured_parent
        and configured_display
        and re.fullmatch(r"[0-9a-fA-F-]{36}", approved_user_id)
        and re.fullmatch(r"[0-9a-fA-F-]{36}", configured_user_id)
        and re.fullmatch(r"[0-9a-fA-F-]{36}", configured_parent)
        and re.fullmatch(r"[^@\s]+@[^@\s]+", configured_upn)
        and approved_user_id.casefold() == configured_user_id.casefold()
    )
    profile_contract = {
        "mode": mode or ("existing-file" if profile_asset.is_file() else ""),
        "sourceHash": source_hash,
        "promptHash": (
            hashlib.sha256(
                str(profile.get("prompt") or "").encode("utf-8")
            ).hexdigest()
            if mode == "generate"
            else ""
        ),
        "sourceUpn": (
            str(profile.get("upn") or "")
            if mode == "entra"
            else ""
        ),
        "assetHash": file_hash(profile_asset),
        "approvedUserId": approved_user_id,
        "configuredUserId": configured_user_id,
        "configuredUpn": configured_upn,
        "configuredInstanceAppId": configured_parent,
        "configuredDisplayName": configured_display,
        "valid": identity_contract_valid,
    }

    host_path = package_dir / "host_agent_server.py"
    host_relative = host_path.relative_to(target).as_posix()
    host_preview = pairs[host_relative]
    prompt_path = package_dir / "prompts" / "system.md"
    prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
    expected_prompt = merge_managed_prompt(
        prompt.encode("utf-8"), manifest
    ).decode("utf-8")
    prompt_marker_missing = expected_prompt != prompt
    missing_env = [
        key for key in (
            "AGENT_NAME", "AGENT_DISPLAY_NAME", "DATAVERSE_URL", "PUBLISHER_PREFIX",
            "FOUNDRY_PROJECT_ENDPOINT", "WORK_IQ_RUNTIME_TOOLBOX_VERSION",
        ) if not env.get(key)
    ]

    capability_checks = {
        "managed-code": not actions,
        "canonical-skills": not missing_skills,
        "canonical-skill-hashes": not skill_drift and not skill_state_missing,
        "installed-skill-catalog": installed_skill_count >= manifest["minimumInstalledSkills"],
        "runtime-packages": not missing_packages and not requirements_changes,
        "work-iq-13-tools": not missing_work_iq,
        "first-stage-cases": not missing_cases,
        "business-flow-scenarios": not missing_scenarios,
        "profile-identity-contract": identity_contract_valid,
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
        "requirementUpdates": requirements_changes,
        "requirementMergeSafe": requirements_safe,
        "missingSkills": missing_skills,
        "skillDrift": sorted(set(skill_drift)),
        "skillStateMissing": skill_state_missing,
        "installedSkillCount": installed_skill_count,
        "minimumInstalledSkills": manifest["minimumInstalledSkills"],
        "missingWorkIqTools": missing_work_iq,
        "missingAcceptanceCases": missing_cases,
        "missingScenarios": missing_scenarios,
        "profilePhoto": profile_contract,
        "promptMarkerMissing": prompt_marker_missing,
        "missingEnvironment": missing_env,
        "hostPreview": {
            "path": host_relative,
            "currentHash": file_hash(host_path) if host_path.is_file() else "",
            "expectedHash": content_hash(
                host_path, host_preview["content"]
            ),
            "supported": host_preview.get("previewError") is None,
        },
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


def run_e2e(
    target: Path,
    env_path: Path,
    root: Path,
    runtime_version: str = "",
    *,
    baseline: bool = False,
) -> dict:
    canonical_script = root / "scripts" / "test_first_stage.py"
    consent_script = root / "scripts" / "check_teams_e2e_consent.py"
    if not canonical_script.is_file() or not consent_script.is_file():
        raise ValueError("The current foundry-autopilot skill has no canonical E2E runner.")
    consent = subprocess.run(
        [
            sys.executable,
            str(consent_script),
            "--env",
            str(env_path),
        ],
        cwd=target,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if consent.returncode != 0:
        output = ((consent.stdout or "") + (consent.stderr or "")).strip()
        return {
            "measured": False,
            "status": "blocked",
            "returnCode": consent.returncode,
            "report": str(
                target / "regression" / "first-stage-results.json"
            ),
            "outputTail": output[-4_000:],
            "consent": "not-ready",
        }
    target_script = target / "scripts" / "test_first_stage.py"
    script = (
        target_script
        if baseline and target_script.is_file()
        else canonical_script
    )
    command = [
        sys.executable, str(script), "--target", str(target), "--env", str(env_path), "--execute",
    ]
    if baseline and script.read_bytes() == canonical_script.read_bytes():
        command.append("--baseline")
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
        "consent": "owner-principal-ready",
    }


def check_installed_skills(
    target: Path, package_dir: Path, env_path: Path, root: Path, env: dict,
) -> dict:
    result = subprocess.run(
        [
            sys.executable, str(root / "scripts" / "install_agent_skills.py"),
            "--target", str(package_dir), "--check", "--env", str(env_path),
        ],
        cwd=target,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={**os.environ, **env},
    )
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    return {
        "passed": result.returncode == 0,
        "returnCode": result.returncode,
        "outputHash": stable_hash(output),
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


def deploy_existing_container(target: Path, deploy: Path, env: dict, root: Path) -> None:
    result = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(deploy),
            "-ContainerOnly", "-ConfirmExistingTemplate",
        ],
        cwd=target,
        check=False,
        env={
            **os.environ,
            **env,
            "FOUNDRY_AUTOPILOT_SKILL_ROOT": str(root),
        },
    )
    if result.returncode != 0:
        raise ValueError("Existing Autopilot container-only deployment failed.")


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
    if any(
        action.get("kind") == "unsupported-preview"
        for action in plan["static"].get("actions", [])
    ):
        raise ValueError(
            "The host patch anchors are not supported. No approved byte range can "
            "be applied; stop and update the quickstart patch contract."
        )
    host_preview = plan["static"].get("hostPreview") or {}
    host_relative = host_preview.get("path") or ""
    if not host_relative:
        raise ValueError("The audit plan does not bind the existing host preview.")
    host_path = target / host_relative
    current_host_hash = file_hash(host_path) if host_path.is_file() else ""
    if (
        current_host_hash != host_preview.get("currentHash")
        or not host_preview.get("supported")
    ):
        raise ValueError(
            "host_agent_server.py changed after the audit plan was approved; "
            "re-run existing-audit."
        )
    backup_root = (
        target / "regression" / "existing-autopilot-backups"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    )
    previous_manifest = load_json(target / scaffold.MANAGED_FILE_MANIFEST).get("files") or {}
    pairs = managed_pairs(target, package_dir, root, variables, scaffold)
    changed: list[str] = []
    for relative, pair in sorted(pairs.items()):
        if pair.get("previewError"):
            raise ValueError(pair["previewError"])
        destination = pair["destination"]
        expected = pair["content"]
        if (
            destination.is_file()
            and comparable_bytes(destination, destination.read_bytes())
            == comparable_bytes(destination, expected)
        ):
            continue
        current_hash = file_hash(destination)
        safe = (
            not destination.exists()
            or previous_manifest.get(relative) == current_hash
            or pair.get("mergeSafe") is True
        )
        if not safe and not allow_managed_overwrite:
            continue
        if destination.exists():
            backup_file(target, destination, backup_root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(expected)
        changed.append(relative)

    skills_to_repair = sorted(set(
        plan["static"]["missingSkills"] + plan["static"]["skillDrift"]
    ))
    skill_state_missing = bool(plan["static"]["skillStateMissing"])
    skill_installer_failed = not plan["static"].get(
        "skillInstallerCheck", {"passed": True}
    ).get("passed", True)
    catalog_gap = plan["static"]["installedSkillCount"] < plan["static"]["minimumInstalledSkills"]
    full_skill_install = catalog_gap or skill_state_missing or skill_installer_failed
    if skills_to_repair or catalog_gap or skill_state_missing or skill_installer_failed:
        if (
            catalog_gap
            or skill_state_missing
            or skill_installer_failed
            or skills_to_repair
        ) and not allow_managed_overwrite:
            raise ValueError(
                "The installed Skill catalog is missing, stale, or below the scaffolded minimum. Review it and "
                "use --allow-managed-overwrite for the managed catalog replacement."
            )
        skills_backup = backup_root / (package_dir / "skills").relative_to(target)
        if (package_dir / "skills").is_dir():
            shutil.copytree(package_dir / "skills", skills_backup, dirs_exist_ok=True)
        install_command = [
            sys.executable, str(root / "scripts" / "install_agent_skills.py"),
            "--target", str(package_dir), "--env", str(env_path),
        ]
        if not full_skill_install:
            for name in skills_to_repair:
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
    static = audit_static(
        target,
        env,
        variables,
        package_dir,
        root,
        scaffold,
        _decisions,
        decisions_path,
    )
    skill_check = check_installed_skills(
        target, package_dir, env_path, root, env
    )
    static["skillInstallerCheck"] = skill_check
    static["capabilityChecks"]["skill-installer-check"] = skill_check["passed"]
    if not skill_check["passed"]:
        static["status"] = "gaps-found"
        skills_relative = (package_dir / "skills").relative_to(target).as_posix()
        if skills_relative not in static["conflicts"]:
            static["conflicts"].append(skills_relative)
        static["actions"].append({
            "path": skills_relative,
            "kind": "refresh",
            "safe": False,
            "currentHash": "skill-installer-check-failed",
            "expectedHash": "skill-installer-check-passed",
        })
    return {
        "changed": changed,
        "backupRoot": str(backup_root) if backup_root.exists() else "",
        "postApply": static,
    }


def prepare_existing_profile_photo(
    target: Path,
    env_path: Path,
    env: dict,
    decisions: dict,
    decisions_path: Path,
    root: Path,
    scaffold,
    planned_profile: dict,
) -> dict[str, str]:
    profile = decisions.get("profileImage") or {}
    if isinstance(profile, str):
        profile = {"mode": "file", "path": profile}
    mode = str(profile.get("mode") or "").strip()
    asset = target / "assets" / "profile.png"
    approval = load_json(target / "autopilot-approval.json")
    user_id = str(env.get("AGENTIC_USER_ID") or "").strip()
    upn = str(env.get("AGENT_UPN") or "").strip()
    instance_app_id = str(env.get("AGENT_INSTANCE_APP_ID") or "").strip()
    approved_user_id = str(approval.get("hiredUserId") or "").strip()
    if (
        not approved_user_id
        or not user_id
        or not upn
        or not instance_app_id
        or approved_user_id.casefold() != user_id.casefold()
        or not re.fullmatch(r"[0-9a-fA-F-]{36}", approved_user_id)
        or not re.fullmatch(r"[0-9a-fA-F-]{36}", user_id)
        or not re.fullmatch(r"[0-9a-fA-F-]{36}", instance_app_id)
        or not re.fullmatch(r"[^@\s]+@[^@\s]+", upn)
    ):
        raise ValueError(
            "The existing-audit identity is not bound to the hired agent user."
        )
    child_env = {
        **os.environ,
        **env,
        "PYTHONIOENCODING": "utf-8",
    }

    def run(script: str, *arguments: str) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(root / "scripts" / script),
                *arguments,
            ],
            cwd=target,
            env=child_env,
            check=False,
        )
        if result.returncode:
            raise ValueError(
                f"{script} failed (exit {result.returncode}); "
                "the agent profile photo is not verified."
            )

    if mode == "file":
        scaffold.place_profile_image(
            decisions, target, decisions_path.parent
        )
    elif mode == "entra":
        source = str(profile.get("upn") or "").strip()
        run(
            "fetch_entra_profile_photo.py",
            "--env",
            str(env_path),
            "--out",
            str(asset),
            *(["--upn", source] if source else []),
        )
    elif mode == "generate" and not asset.is_file():
        prompt = str(profile.get("prompt") or "").strip()
        if not prompt or not env.get("IMAGE_MODEL_DEPLOYMENT"):
            raise ValueError(
                "Generated profile photos require a prompt and "
                "IMAGE_MODEL_DEPLOYMENT."
            )
        prompt_file = target / "assets" / "profile-prompt.txt"
        prompt_file.parent.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text(prompt + "\n", encoding="utf-8")
        run(
            "generate_profile_image.py",
            "--env",
            str(env_path),
            "--prompt-file",
            str(prompt_file),
            "--out",
            str(asset),
        )
    if not asset.is_file():
        raise ValueError(
            "The existing project has no assets/profile.png for first-stage E2E."
        )
    display_name = str(env.get("AGENT_DISPLAY_NAME") or "").strip()
    planned_display_name = str(
        planned_profile.get("configuredDisplayName") or ""
    ).strip()
    planned_identity = {
        "userId": str(planned_profile.get("configuredUserId") or ""),
        "upn": str(planned_profile.get("configuredUpn") or ""),
        "instanceAppId": str(
            planned_profile.get("configuredInstanceAppId") or ""
        ),
    }
    current_identity = {
        "userId": user_id,
        "upn": upn,
        "instanceAppId": instance_app_id,
    }
    if (
        display_name != planned_display_name
        or current_identity != planned_identity
    ):
        raise ValueError(
            "The approved profile identity changed after the audit plan hash."
        )
    if not display_name:
        raise ValueError(
            "AGENT_DISPLAY_NAME is required for "
            "first-stage profile verification."
        )
    run(
        "set_agent_user_display_name.py",
        "--user-id",
        user_id,
        "--display-name",
        display_name,
        "--expected-upn",
        upn,
        "--identity-parent-id",
        instance_app_id,
    )
    run(
        "set_agent_user_photo.py",
        "--env",
        str(env_path),
        "--user-id",
        user_id,
        "--expected-upn",
        upn,
        "--identity-parent-id",
        instance_app_id,
        "--icon",
        str(asset),
    )
    return {
        "mode": mode or "existing-file",
        "asset": "assets/profile.png",
        "displayName": display_name,
        "uploadedTo": upn,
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
        if args.deploy and not args.apply:
            raise ValueError("--deploy requires --apply in the existing-project route.")
        if args.post_e2e and not args.apply:
            raise ValueError("--post-e2e requires --apply.")
        env, _decisions, variables, package_dir = load_context(
            target, env_path, args.decisions, scaffold
        )
        static = audit_static(
            target,
            env,
            variables,
            package_dir,
            root,
            scaffold,
            _decisions,
            args.decisions or target / "first-stage.decisions.json",
        )
        skill_check = check_installed_skills(
            target, package_dir, env_path, root, env
        )
        static["skillInstallerCheck"] = skill_check
        static["capabilityChecks"]["skill-installer-check"] = skill_check["passed"]
        if not skill_check["passed"]:
            static["status"] = "gaps-found"
            skills_relative = (package_dir / "skills").relative_to(target).as_posix()
            if skills_relative not in static["conflicts"]:
                static["conflicts"].append(skills_relative)
            static["actions"].append({
                "path": skills_relative,
                "kind": "refresh",
                "safe": False,
                "currentHash": "skill-installer-check-failed",
                "expectedHash": "skill-installer-check-passed",
            })
        previous_report = load_json(report_path)
        baseline = run_e2e(
            target,
            env_path,
            root,
            args.runtime_version or "",
            baseline=True,
        ) if args.run_baseline_e2e else (
            previous_report.get("baselineE2E") if args.apply else None
        )
        plan = build_plan(static, baseline, target)
        if args.apply:
            previous_hash = previous_report.get("planHash")
            if (
                not args.expected_plan_hash
                or args.expected_plan_hash != previous_hash
                or args.expected_plan_hash != plan["planHash"]
            ):
                raise ValueError(
                    "Apply requires the exact unchanged audit plan hash. Re-run existing-audit "
                    "after reviewing the current files and retry with that plan hash."
                )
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
        applied = apply_plan(
            target, env_path, root, scaffold, plan,
            allow_managed_overwrite=args.allow_managed_overwrite,
            decisions_path=args.decisions,
        )
        final = {**plan, "applied": applied, "appliedAt": datetime.now(timezone.utc).isoformat()}
        write_report(target, final)
        if applied["postApply"]["status"] != "ready":
            raise ValueError("Managed overlay was applied but the post-apply capability audit is still incomplete.")
        skill_check = check_installed_skills(
            target, package_dir, env_path, root, env
        )
        final["postApplySkillCheck"] = skill_check
        if not skill_check["passed"]:
            write_report(target, final)
            return 2
        if args.deploy:
            deploy = target / "deploy.ps1"
            if not deploy.is_file():
                raise ValueError("deploy.ps1 is missing; the existing project has no verified container-only path.")
            deploy_existing_container(target, deploy, env, root)
        if args.post_e2e:
            final["profilePhoto"] = prepare_existing_profile_photo(
                target,
                env_path,
                env,
                _decisions,
                args.decisions or target / "first-stage.decisions.json",
                root,
                scaffold,
                plan["static"]["profilePhoto"],
            )
            final["postApplyE2E"] = run_e2e(
                target, env_path, root, args.runtime_version or ""
            )
            if final["postApplyE2E"]["status"] != "passed":
                write_report(target, final)
                return 2
        write_report(target, final)
        print(json.dumps({"status": "applied", **applied}, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        if target.is_dir():
            previous = load_json(report_path)
            if previous.get("planHash"):
                write_report(target, {
                    **previous,
                    "lastAttempt": {
                        "status": "blocked", "error": str(error),
                        "at": datetime.now(timezone.utc).isoformat(),
                    },
                })
            else:
                write_report(target, {
                    "route": "existing-audit", "status": "blocked",
                    "error": str(error), "at": datetime.now(timezone.utc).isoformat(),
                })
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
