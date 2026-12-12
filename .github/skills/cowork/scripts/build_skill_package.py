#!/usr/bin/env python3
"""Build a validated skill-only Cowork package with connector-free defaults."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNRESOLVED_TOKEN = re.compile(
    r"\$\{[A-Z][A-Z0-9_]*\}|__[A-Z][A-Z0-9_]*__",
)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def normalized_skill_folder(value: object, index: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SystemExit(f"agentSkills[{index}].folder must be non-empty")
    normalized = value.removeprefix("./").strip("/")
    parts = Path(normalized).parts
    if (
        not parts
        or parts[0] != "skills"
        or len(parts) != 2
        or ".." in parts
        or Path(normalized).is_absolute()
    ):
        raise SystemExit(f"Invalid agentSkills[{index}].folder: {value}")
    return normalized


def read_manifest(plugin_root: Path) -> tuple[dict, list[str]]:
    manifest_path = plugin_root / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"manifest.json is missing: {manifest_path}")
    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8-sig"),
        object_pairs_hook=lambda pairs: _reject_duplicate_pairs(
            pairs,
            "manifest.json",
        ),
    )
    skills = manifest.get("agentSkills") or []
    if not skills:
        raise SystemExit("manifest.agentSkills must contain at least one skill")
    folders: list[str] = []
    for index, skill in enumerate(skills):
        folder = skill.get("folder") if isinstance(skill, dict) else None
        normalized = normalized_skill_folder(folder, index)
        if normalized in folders:
            raise SystemExit(f"Duplicate agentSkills folder: {normalized}")
        folders.append(normalized)
        source = plugin_root / normalized / "SKILL.md"
        if not source.is_file():
            raise SystemExit(f"Manifest skill is missing: {source}")
    available = {
        f"skills/{path.name}"
        for path in (plugin_root / "skills").glob("*")
        if path.is_dir()
    }
    undeclared = sorted(available - set(folders))
    if undeclared:
        raise SystemExit(
            "Undeclared skill directories would be packaged: "
            + ", ".join(undeclared),
        )
    return manifest, folders


def _reject_duplicate_pairs(
    pairs: list[tuple[str, object]],
    label: str,
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SystemExit(f"Duplicate JSON key '{key}' in {label}")
        result[key] = value
    return result


def build(
    plugin_root: Path,
    output: Path,
    *,
    skip_visual_output: bool = False,
) -> str:
    plugin_root = plugin_root.resolve()
    manifest, skill_folders = read_manifest(plugin_root)
    connectors = manifest.get("agentConnectors") or []
    if connectors:
        raise SystemExit(
            "agentConnectors must be empty for this skill-only builder. "
            "Use build_agent_package.ps1 for the approved custom-connector workflow.",
        )
    for required in ("color.png", "outline.png"):
        if not (plugin_root / required).is_file():
            raise SystemExit(f"Required package file is missing: {required}")
    frontmatter = load_module(
        "cowork_frontmatter",
        HERE / "validate_skill_frontmatter.py",
    )
    checker = load_module(
        "cowork_visual_output",
        HERE / "check_visual_output.py",
    )
    sanitizer = load_module(
        "update_skill_validator",
        HERE.parents[1] / "update-skills" / "scripts" / "validate_skill.py",
    )
    manifest_raw = (plugin_root / "manifest.json").read_text(encoding="utf-8-sig")
    manifest_for_scan = re.sub(
        r'("id"\s*:\s*")[0-9a-fA-F-]{36}(")',
        r'\1<MANIFEST_ID>\2',
        manifest_raw,
        count=1,
    )
    manifest_report = sanitizer.Report("Cowork manifest")
    with tempfile.TemporaryDirectory() as manifest_temporary:
        manifest_scan_path = Path(manifest_temporary) / "manifest.json"
        manifest_scan_path.write_text(
            manifest_for_scan,
            encoding="utf-8",
        )
        sanitizer.scan_secrets(manifest_scan_path, manifest_report)
    manifest_text = manifest_raw
    unresolved_token = (
        re.search(r"\$\{[A-Z][A-Z0-9_]*\}", manifest_text)
        or re.search(r"__[A-Z][A-Z0-9_]*__", manifest_text)
    )
    if (
        manifest_report.errors
        or manifest_report.warnings
        or unresolved_token
    ):
        details = manifest_report.errors + manifest_report.warnings
        if unresolved_token:
            details.append(f"unresolved manifest token: {unresolved_token.group(0)}")
        raise SystemExit("Manifest sanitization failed: " + "; ".join(details))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        temporary_root = Path(temporary)
        selected_skills = temporary_root / "selected-skills"
        selected_skills.mkdir()
        for folder in skill_folders:
            source = plugin_root / folder
            destination = selected_skills / Path(folder).name
            if source.is_symlink() or any(
                path.is_symlink() for path in source.rglob("*")
            ):
                raise SystemExit(f"Symbolic links are not allowed in {folder}")
            shutil.copytree(source, destination)
        composed = checker.compose(
            selected_skills,
            temporary_root / "composed",
            assets=plugin_root / "assets"
            if (plugin_root / "assets").is_dir()
            else None,
        )
        if frontmatter.validate_skills_root(composed) != 0:
            raise SystemExit("Cowork skill frontmatter validation failed")
        if not skip_visual_output:
            findings = checker.check(composed)
            if findings:
                details = "\n".join(
                    f"- {finding.skill}: {finding.message}"
                    for finding in findings
                )
                raise SystemExit(
                    f"Cowork visual output validation failed:\n{details}",
                )
        secret_report = sanitizer.Report("Cowork package")
        for path in sorted(composed.rglob("*")):
            if path.is_file():
                sanitizer.scan_secrets(path, secret_report)
        if secret_report.errors or secret_report.warnings:
            details = "\n".join(
                f"- {item}"
                for item in secret_report.errors + secret_report.warnings
            )
            raise SystemExit(f"Package content sanitization failed:\n{details}")
        staged_output = temporary_root / "staged.zip"
        with zipfile.ZipFile(
            staged_output,
            "w",
            compression=zipfile.ZIP_DEFLATED,
        ) as archive:
            for name in ("manifest.json", "color.png", "outline.png"):
                archive.write(plugin_root / name, name)
            for path in sorted(composed.rglob("*")):
                if path.is_file():
                    archive.write(
                        path,
                        (Path("skills") / path.relative_to(composed)).as_posix(),
                    )

        with zipfile.ZipFile(staged_output) as archive:
            names = archive.namelist()
            if "manifest.json" not in names:
                raise SystemExit("manifest.json is not at the ZIP root")
            required_skills = {
                f"{folder}/SKILL.md" for folder in skill_folders
            }
            missing = required_skills - set(names)
            if missing:
                raise SystemExit(f"Declared skills are missing: {sorted(missing)}")
            forbidden_files = [
                name
                for name in names
                if name == ".env"
                or "/.env" in name
                or name.startswith(".git")
                or name.endswith(("~", ".bak"))
            ]
            if forbidden_files:
                raise SystemExit(f"Forbidden package files: {forbidden_files}")
            for name in names:
                if not name.endswith((".json", ".md", ".py", ".html", ".txt")):
                    continue
                body = archive.read(name).decode("utf-8")
                if UNRESOLVED_TOKEN.search(body) or "<!-- include:" in body:
                    raise SystemExit(f"Unresolved placeholder in {name}")
        staged_output.replace(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(
        json.dumps(
            {
                "status": "built",
                "output": str(output),
                "sha256": digest,
                "agentSkills": len(manifest.get("agentSkills") or []),
                "agentConnectors": len(connectors),
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    return digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skip-visual-output", action="store_true")
    args = parser.parse_args()
    build(
        args.plugin_root,
        args.output.resolve(),
        skip_visual_output=args.skip_visual_output,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
