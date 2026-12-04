"""Install Agent Skills (SKILL.md bundles) into a scaffolded AI teammate.

The Copilot SDK runtime can load skills from a directory, but host discovery is deliberately off
(``EnableConfigDiscovery = false``): an agent must never inherit whatever happens to sit on the
machine it runs on. So skills are *shipped with the agent* - downloaded here, copied into
``<target>/skills/``, and published to App Service as part of the app.

Source of truth is a GitHub release. Preferred path is one ``skills-manifest.json`` asset that
lists every skill with a sha256; that makes the install deterministic and verifiable. Releases
published before the manifest existed are still supported through the releases API.

The released catalog is followed by this skill's local canonical overlays. Local additions have
source hashes in ``.installed.json`` and a failed install blocks Autopilot publication.

Usage:
    python scripts/install_agent_skills.py --target .
    python scripts/install_agent_skills.py --target . --check
    python scripts/install_agent_skills.py --target . --only powerpoint-builder --only daily-brief
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

DEFAULT_REPO = "geekfujiwara/copilot-cowork-skills"
MANIFEST_ASSET = "skills-manifest.json"
STATE_FILE = ".installed.json"
USER_AGENT = "foundry-autopilot-skill-installer"
# A skill folder without this file is not a skill; the runtime would silently ignore it.
SKILL_ENTRY = "SKILL.md"
LOCAL_SKILLS_DIR = Path(__file__).resolve().parents[1] / "templates" / "foundry-autopilot" / "agent-skills"
OVERLAY_MARKER = "<!-- foundry-autopilot-local-overlay -->"


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def fetch(url: str) -> bytes:
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    # A token lifts the 60 req/hr anonymous API limit. Never required, never logged.
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def release_manifest(repo: str, tag: str) -> tuple[str, list[dict]]:
    """Returns (tag, skills). Uses the manifest asset when the release publishes one."""
    base = f"https://github.com/{repo}/releases"
    manifest_url = (
        f"{base}/latest/download/{MANIFEST_ASSET}" if tag == "latest"
        else f"{base}/download/{tag}/{MANIFEST_ASSET}"
    )
    try:
        manifest = json.loads(fetch(manifest_url).decode("utf-8"))
        return str(manifest.get("tag", tag)), list(manifest.get("skills", []))
    except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError):
        pass

    api = f"https://api.github.com/repos/{repo}/releases"
    api_url = f"{api}/latest" if tag == "latest" else f"{api}/tags/{tag}"
    try:
        release = json.loads(fetch(api_url).decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise SystemExit(
            f"Could not read release {tag!r} from {repo}: HTTP {error.code}. "
            "Check the repository name, or set GITHUB_TOKEN if the API is rate limiting you."
        )
    skills = [
        {"name": asset["name"][: -len(".zip")], "zip": asset["name"], "url": asset["browser_download_url"]}
        for asset in release.get("assets", [])
        if asset.get("name", "").endswith(".zip") and asset["name"] != "skills-all.zip"
    ]
    if not skills:
        raise SystemExit(f"Release {release.get('tag_name', tag)!r} of {repo} publishes no skill ZIPs.")
    return str(release.get("tag_name", tag)), skills


def asset_url(repo: str, tag: str, skill: dict) -> str:
    if skill.get("url"):
        return str(skill["url"])
    return f"https://github.com/{repo}/releases/download/{tag}/{skill['zip']}"


def extract(payload: bytes, destination: Path) -> None:
    """Zip entries are attacker-controlled input as far as this process is concerned: a crafted
    name like ``../../appsettings.json`` would otherwise overwrite the agent's own files."""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        members = []
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts:
                raise SystemExit(f"Refusing unsafe path in {destination.name}.zip: {info.filename}")
            members.append((info, name))
        if destination.exists():
            shutil.rmtree(destination)
        for info, name in members:
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, path.open("wb") as target:
                shutil.copyfileobj(source, target)


def install(
    repo: str, tag: str, skills: list[dict], root: Path, wanted: set[str], skipped: set[str]
) -> list[str]:
    installed: list[str] = []
    root.mkdir(parents=True, exist_ok=True)
    for skill in skills:
        name = str(skill["name"])
        if wanted and name not in wanted:
            continue
        if name in skipped:
            continue
        payload = fetch(asset_url(repo, tag, skill))
        expected = str(skill.get("sha256", ""))
        if expected:
            actual = hashlib.sha256(payload).hexdigest()
            if actual != expected:
                raise SystemExit(f"{name}.zip failed its sha256 check (manifest {expected}, got {actual}).")
        destination = root / name
        extract(payload, destination)
        if not (destination / SKILL_ENTRY).is_file():
            raise SystemExit(f"{name}.zip does not contain {SKILL_ENTRY}; the runtime would ignore it.")
        installed.append(name)
    return installed


def read_state(root: Path) -> dict:
    path = root / STATE_FILE
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def write_state(root: Path, repo: str, tag: str, installed: list[str]) -> None:
    (root / STATE_FILE).write_text(
        json.dumps({"repo": repo, "tag": tag, "skills": sorted(installed)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    if not root.is_dir():
        return ""
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def merge_overlay(target: Path, source: Path) -> str:
    addition = source.read_text(encoding="utf-8-sig").strip()
    current = target.read_text(encoding="utf-8-sig")
    start = current.find(OVERLAY_MARKER)
    if start >= 0:
        current = current[:start].rstrip()
    else:
        current = current.rstrip()
    target.write_text(
        f"{current}\n\n{OVERLAY_MARKER}\n{addition}\n", encoding="utf-8"
    )
    return hashlib.sha256(addition.encode()).hexdigest()


def install_local(
    root: Path, source: Path, wanted: set[str], skipped: set[str]
) -> tuple[set[str], dict[str, str], dict[str, str]]:
    installed: set[str] = set()
    hashes: dict[str, str] = {}
    overlays: dict[str, str] = {}
    if not source.is_dir():
        raise SystemExit(f"Local skill source is missing: {source}")
    for folder in sorted(source.iterdir()):
        if not folder.is_dir():
            continue
        entry = folder / SKILL_ENTRY
        if not entry.is_file():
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
    overlay_dir = source / "overlays"
    if overlay_dir.is_dir():
        for overlay in sorted(overlay_dir.glob("*.md")):
            name = overlay.stem
            if (wanted and name not in wanted) or name in skipped:
                continue
            target = root / name / SKILL_ENTRY
            if not target.is_file():
                raise SystemExit(
                    f"Local overlay {overlay.name} has no installed base skill {name}; "
                    "publish the base skill or add a complete local SKILL.md."
                )
            overlays[name] = merge_overlay(target, overlay)
    return installed, hashes, overlays


def check(
    root: Path, repo: str, tag: str, skills: list[dict],
    local_skills: set[str], local_hashes: dict[str, str], overlay_hashes: dict[str, str],
) -> int:
    """Drift here is silent at runtime: the agent still answers, just without the procedure the
    prompt assumes it has."""
    state = read_state(root)
    problems: list[str] = []
    if not state:
        problems.append(f"{root}/{STATE_FILE} is missing; run install_agent_skills.py first")
    else:
        if state.get("repo") != repo:
            problems.append(f"installed from {state.get('repo')}, expected {repo}")
        if state.get("tag") != tag:
            problems.append(f"installed tag {state.get('tag')}, latest is {tag}")
    available = {str(skill["name"]) for skill in skills} | local_skills
    on_disk = {path.name for path in root.glob("*") if (path / SKILL_ENTRY).is_file()}
    for name in sorted(on_disk - available):
        problems.append(f"{name} is installed but no longer published by {repo}")
    for name in sorted(set(state.get("skills", [])) - on_disk):
        problems.append(f"{name} is recorded as installed but {SKILL_ENTRY} is missing on disk")
    for name, expected in local_hashes.items():
        actual = tree_hash(root / name)
        if not actual or actual != expected:
            problems.append(f"local skill {name} differs from the scaffolded source hash")
    for name, expected in overlay_hashes.items():
        target = root / name / SKILL_ENTRY
        actual = target.read_text(encoding="utf-8-sig") if target.is_file() else ""
        part = actual.partition(OVERLAY_MARKER)[2].strip().encode()
        if hashlib.sha256(part).hexdigest() != expected:
            problems.append(f"skill overlay {name} differs from the scaffolded source hash")

    print(f"repo   : {repo}")
    print(f"tag    : {tag}")
    print(f"skills : {len(on_disk)} installed ({', '.join(sorted(on_disk)) or 'none'})")
    for problem in problems:
        print(f"NG: {problem}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=".", help="Scaffolded agent directory.")
    parser.add_argument("--repo", help=f"owner/name publishing skill ZIPs. Default {DEFAULT_REPO}.")
    parser.add_argument("--tag", help="Release tag, or 'latest'. Default latest.")
    parser.add_argument("--only", action="append", default=[], help="Install just this skill. Repeatable.")
    parser.add_argument("--skip", action="append", default=[], help="Do not install this skill. Repeatable.")
    parser.add_argument("--local-skills-dir", type=Path, default=LOCAL_SKILLS_DIR,
                        help="Local skills and overlays to install after the release.")
    parser.add_argument("--check", action="store_true", help="Report drift without downloading anything.")
    parser.add_argument("--env", default=".env")
    args = parser.parse_args()

    load_env(Path(args.env))
    repo = args.repo or os.environ.get("AGENT_SKILLS_REPO") or DEFAULT_REPO
    tag = args.tag or os.environ.get("AGENT_SKILLS_TAG") or "latest"
    root = Path(args.target).resolve() / "skills"

    resolved_tag, skills = release_manifest(repo, tag)
    wanted = set(args.only)
    skipped = set(args.skip)
    local_names = {
        folder.name for folder in args.local_skills_dir.iterdir()
        if folder.is_dir() and (folder / SKILL_ENTRY).is_file()
        and (not wanted or folder.name in wanted) and folder.name not in skipped
    } if args.local_skills_dir.is_dir() else set()
    local_hashes = {name: tree_hash(args.local_skills_dir / name) for name in local_names}

    if args.check:
        overlays = {
            path.stem: hashlib.sha256(path.read_text(encoding="utf-8-sig").strip().encode()).hexdigest()
            for path in (args.local_skills_dir / "overlays").glob("*.md")
            if (not wanted or path.stem in wanted) and path.stem not in skipped
        }
        return check(root, repo, resolved_tag, skills, local_names, local_hashes, overlays)

    previous = read_state(root)
    remote = install(repo, resolved_tag, skills, root, wanted, skipped)
    local_names, local_hashes, overlay_hashes = install_local(
        root, args.local_skills_dir, wanted, skipped
    )
    installed = set(remote) | set(local_names)
    if wanted or skipped:
        on_disk = {
            path.name for path in root.glob("*")
            if (path / SKILL_ENTRY).is_file()
        }
        installed |= set(previous.get("skills") or []) & on_disk
    installed_names = sorted(installed)
    local_hashes = {
        **(previous.get("localSkillHashes") or {}),
        **local_hashes,
    }
    overlay_hashes = {
        **(previous.get("overlayHashes") or {}),
        **overlay_hashes,
    }
    state = {"repo": repo, "tag": resolved_tag, "skills": installed,
             "localSkillHashes": local_hashes, "overlayHashes": overlay_hashes}
    state["skills"] = installed_names
    (root / STATE_FILE).write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Installed {len(installed)} skills into {root}")
    for name in installed:
        print(f"  + {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
