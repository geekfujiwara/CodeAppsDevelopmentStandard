"""Install and verify the skill catalog bundled with the development skill."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

STATE_FILE = ".installed.json"
SKILL_ENTRY = "SKILL.md"
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates" / "foundry-autopilot"
BUNDLED_SKILLS_DIR = Path(__file__).resolve().parents[1] / "references" / "bundled-skills"
LOCAL_SKILLS_DIR = TEMPLATE_DIR / "agent-skills"
OVERLAY_MARKER = "<!-- foundry-autopilot-local-overlay -->"


def tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    if not root.is_dir():
        return ""
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def read_state(root: Path) -> dict:
    path = root / STATE_FILE
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SystemExit(f"Invalid skill state {path}: {error}") from error


def merge_overlay(target: Path, source: Path) -> str:
    addition = source.read_text(encoding="utf-8-sig").strip()
    current = target.read_text(encoding="utf-8-sig")
    current = current.partition(OVERLAY_MARKER)[0].rstrip()
    target.write_text(f"{current}\n\n{OVERLAY_MARKER}\n{addition}\n", encoding="utf-8")
    return hashlib.sha256(addition.encode()).hexdigest()


def install_local(
    root: Path, source: Path, wanted: set[str], skipped: set[str]
) -> tuple[set[str], dict[str, str], dict[str, str]]:
    if not source.is_dir():
        raise SystemExit(f"Local skill source is missing: {source}")
    installed: set[str] = set()
    hashes: dict[str, str] = {}
    overlays: dict[str, str] = {}
    for folder in sorted(source.iterdir()):
        if not folder.is_dir() or not (folder / SKILL_ENTRY).is_file():
            continue
        name = folder.name
        if (wanted and name not in wanted) or name in skipped:
            continue
        destination = root / name
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(folder, destination)
        installed.add(name)
        hashes[name] = tree_hash(destination)
    for overlay in sorted((source / "overlays").glob("*.md")):
        name = overlay.stem
        if (wanted and name not in wanted) or name in skipped:
            continue
        target = root / name / SKILL_ENTRY
        if not target.is_file():
            raise SystemExit(f"Local overlay {overlay.name} has no installed base skill {name}.")
        overlays[name] = merge_overlay(target, overlay)
    return installed, hashes, overlays


def assemble(root: Path, bundled: Path, local: Path, wanted: set[str], skipped: set[str]) -> set[str]:
    if not bundled.is_dir():
        raise SystemExit(f"Bundled skill source is missing: {bundled}")
    license_path = bundled / "LICENSE"
    if not license_path.is_file():
        raise SystemExit(f"Bundled skill license is missing: {license_path}")
    available = {
        folder.name for source in (bundled, local) if source.is_dir()
        for folder in source.iterdir()
        if folder.is_dir() and (folder / SKILL_ENTRY).is_file()
    }
    if not available:
        raise SystemExit(f"No bundled skills found in {bundled} and {local}.")
    unknown = (wanted | skipped) - available
    if unknown:
        raise SystemExit(f"Unknown skills: {', '.join(sorted(unknown))}")
    installed, _, _ = install_local(root, bundled, wanted, skipped)
    for name in installed:
        shutil.copy2(license_path, root / name / "LICENSE")
    local_names, _, _ = install_local(root, local, wanted, skipped)
    return installed | local_names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=".", help="Scaffolded agent directory.")
    parser.add_argument("--only", action="append", default=[], help="Install just this skill. Repeatable.")
    parser.add_argument("--skip", action="append", default=[], help="Do not install this skill. Repeatable.")
    parser.add_argument("--bundled-skills-dir", type=Path, default=BUNDLED_SKILLS_DIR)
    parser.add_argument("--local-skills-dir", type=Path, default=LOCAL_SKILLS_DIR)
    parser.add_argument("--check", action="store_true", help="Verify bundled contents without network access.")
    parser.add_argument("--env", default=".env", help="Retained for scaffold command compatibility.")
    args = parser.parse_args()

    legacy = {"AGENT_SKILLS_REPO", "AGENT_SKILLS_TAG"}
    configured = {key for key in legacy if os.environ.get(key)}
    env_path = Path(args.env)
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() in legacy and value.strip().strip("\"'"):
                configured.add(key.strip())
    if configured:
        print(
            f"WARNING: {', '.join(sorted(configured))} no longer selects a Release; "
            "using the bundled catalog.",
            file=sys.stderr,
        )
    root = Path(args.target).resolve() / "skills"
    wanted, skipped = set(args.only), set(args.skip)
    if wanted & skipped:
        raise SystemExit(f"Skills cannot be both selected and skipped: {', '.join(sorted(wanted & skipped))}")
    with tempfile.TemporaryDirectory(prefix="agent-skills-") as temporary:
        expected = Path(temporary)
        names = assemble(expected, args.bundled_skills_dir, args.local_skills_dir, wanted, skipped)
        hashes = {name: tree_hash(expected / name) for name in sorted(names)}
        previous = read_state(root)
        if args.check:
            problems = []
            if not previous:
                problems.append(f"{root / STATE_FILE} is missing")
            if not (root / "LICENSE").is_file() or (root / "LICENSE").read_bytes() != (args.bundled_skills_dir / "LICENSE").read_bytes():
                problems.append("bundled skill license is missing or differs")
            for name, expected_hash in hashes.items():
                if tree_hash(root / name) != expected_hash:
                    problems.append(f"{name} is missing or differs from the bundled skill")
                if name not in previous.get("skills", []):
                    problems.append(f"{name} is missing from the installed skill state")
            for problem in problems:
                print(f"NG: {problem}")
            print(f"skills : {len(names)} checked")
            return 1 if problems else 0

        root.mkdir(parents=True, exist_ok=True)
        shutil.copy2(args.bundled_skills_dir / "LICENSE", root / "LICENSE")
        for name in sorted(names):
            destination = root / name
            if destination.exists():
                shutil.rmtree(destination)
            shutil.copytree(expected / name, destination)
        existing = {
            path.name for path in root.iterdir()
            if path.is_dir() and (path / SKILL_ENTRY).is_file()
        }
        state = {
            "source": "bundled",
            "skills": sorted(existing),
            "skillHashes": {**previous.get("skillHashes", {}), **hashes},
        }
        (root / STATE_FILE).write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(f"Installed {len(names)} bundled skills into {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
