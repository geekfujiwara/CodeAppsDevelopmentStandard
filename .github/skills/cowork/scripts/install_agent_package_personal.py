"""Cowork プラグイン（agentSkills / agentConnectors を持つ M365 アプリ パッケージ）を、自分だけにインストールする（個人テスト）。

管理センターでの組織公開（Step 8）の前に、作成者本人が Cowork で動作を確かめるための経路。
Microsoft 365 Agents Toolkit の `atk install --scope Personal` と同じ M365 Title サービスの API を、
auth_helper で Agents Toolkit の公開クライアント（初回だけ Device Code）のトークンを取って呼ぶ。

  install   : plan（ZIP の SHA-256 を含む）→ PLAN_HASH 承認 → upload → acquire → poll → launchInfo を読み戻して照合
  status    : launchInfo を読む（読み取りのみ）
  uninstall : plan → PLAN_HASH 承認 → 取得の取り消し → launchInfo が消えたことを確認

例:
  python install_agent_package_personal.py install --package dist/<name>.zip
  python install_agent_package_personal.py install --package dist/<name>.zip --expected-hash <HASH> --apply
  python install_agent_package_personal.py status --title-id U_<GUID>
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import copy
import json
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str((HERE / ".." / ".." / "standard" / "scripts").resolve()))
sys.path.insert(0, str(HERE))
from validate_skill_frontmatter import parse_frontmatter_text  # noqa: E402

validator_spec = importlib.util.spec_from_file_location(
    "update_skill_validator",
    HERE.parents[1] / "update-skills" / "scripts" / "validate_skill.py",
)
if validator_spec is None or validator_spec.loader is None:
    raise RuntimeError("Cannot load the update-skill sanitizer")
sanitizer = importlib.util.module_from_spec(validator_spec)
validator_spec.loader.exec_module(sanitizer)

TOOLKIT_CLIENT_ID = "7ea7c24c-b1f6-4a20-9d11-9ae12e9e7ac0"
BASE = "https://titles.prod.mos.microsoft.com"
LAUNCH_QUERY = "SupportedElementTypes=AgentSkills,AgentConnectors,DeclarativeCopilots,Extensions&ClientDetails="
SKILL_FOLDER = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
UNRESOLVED_TOKEN = re.compile(r"\$\{[A-Z][A-Z0-9_]*\}|__[A-Z][A-Z0-9_]*__")


def canonical_hash(value: dict[str, Any]) -> str:
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def referenced_files(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "file" and isinstance(child, str):
                normalized = child.removeprefix("./").strip("/")
                parts = Path(normalized.replace("\\", "/")).parts
                if (
                    not normalized
                    or "\\" in child
                    or Path(normalized).is_absolute()
                    or ".." in parts
                ):
                    raise SystemExit(f"manifest file reference is invalid: {child}")
                found.add(normalized)
            found.update(referenced_files(child))
    elif isinstance(value, list):
        for child in value:
            found.update(referenced_files(child))
    return found


def reject_duplicate_json_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SystemExit(f"manifest.json contains duplicate key '{key}'")
        result[key] = value
    return result


def manifest_for_sanitization(manifest: dict[str, Any]) -> dict[str, Any]:
    sanitized = copy.deepcopy(manifest)
    sanitized["id"] = "<MANIFEST_ID>"

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "mcpServerUrl" and isinstance(child, str):
                    parsed = urlparse(child)
                    if (
                        parsed.scheme != "https"
                        or not parsed.netloc
                        or parsed.username is not None
                        or parsed.password is not None
                    ):
                        raise SystemExit(
                            "manifest mcpServerUrl はcredentialのないHTTPS URLである必要があります",
                        )
                    if parsed.query or parsed.fragment:
                        raise SystemExit(
                            "manifest mcpServerUrl にqueryまたはfragmentを含められません",
                        )
                    value[key] = "<RUNTIME_MCP_URL>"
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(sanitized)
    return sanitized


def read_package_bytes(
    package_bytes: bytes,
    *,
    label: str,
) -> dict[str, Any]:
    """Validate and summarize the exact bytes that will be uploaded."""
    with zipfile.ZipFile(io.BytesIO(package_bytes)) as archive:
        raw_names = archive.namelist()
        names = set(raw_names)
        if len(raw_names) != len(names):
            raise SystemExit("ZIP に重複 member が含まれています")
        for name in names:
            parts = Path(name.replace("\\", "/")).parts
            if (
                name.startswith("/")
                or "\\" in name
                or ".." in parts
                or any(part in {"", "."} for part in parts)
            ):
                raise SystemExit(f"ZIP member path が不正です: {name}")
        if "manifest.json" not in names:
            raise SystemExit("ZIP のルートに manifest.json がありません（フォルダごと圧縮していないか確認）")
        text = archive.read("manifest.json").decode("utf-8-sig")
        if "__COWORK_OAUTH_REGISTRATION_ID__" in text or "<!-- include:" in text:
            raise SystemExit("ZIP に未解決の referenceId または include が残っています")
        if any(name.startswith(".env") or "/.env" in name for name in names):
            raise SystemExit("ZIP に .env を含めることはできません")
        manifest = json.loads(
            text,
            object_pairs_hook=reject_duplicate_json_keys,
        )
        skill_specs = manifest.get("agentSkills") or []
        if not isinstance(skill_specs, list):
            raise SystemExit("manifest.agentSkills は配列でなければなりません")
        declared_roots: set[str] = set()
        for index, skill_spec in enumerate(skill_specs):
            if not isinstance(skill_spec, dict):
                raise SystemExit(f"agentSkills[{index}] がオブジェクトではありません")
            folder_value = skill_spec.get("folder")
            if not isinstance(folder_value, str) or not folder_value.strip():
                raise SystemExit(f"agentSkills[{index}].folder がありません")
            folder = folder_value.removeprefix("./").strip("/")
            declared_roots.add(folder)
            skill_name = Path(folder).name
            skill_path = f"{folder}/SKILL.md"
            if not folder.startswith("skills/") or not SKILL_FOLDER.fullmatch(skill_name):
                raise SystemExit(f"agentSkills[{index}].folder が不正です: {folder_value}")
            if skill_path not in names:
                raise SystemExit(f"ZIP に {skill_path} がありません")
            frontmatter = archive.read(skill_path).decode("utf-8-sig")
            values, errors = parse_frontmatter_text(frontmatter)
            if errors:
                raise SystemExit(
                    f"{skill_path} の frontmatter が不正です: {'; '.join(errors)}",
                )
            if values.get("name") != skill_name:
                raise SystemExit(
                    f"{skill_path} の frontmatter name がフォルダ名と一致しません",
                )
        packaged_roots = {
            "/".join(name.split("/")[:2])
            for name in names
            if name.startswith("skills/") and name.count("/") >= 1
        }
        undeclared_roots = sorted(packaged_roots - declared_roots)
        if undeclared_roots:
            raise SystemExit(
                "ZIP に manifest で宣言されていない skill があります: "
                + ", ".join(undeclared_roots),
            )
        allowed_files = {
            "manifest.json",
            "color.png",
            "outline.png",
            *referenced_files(manifest),
        }
        for name in names:
            if any(
                name == root or name.startswith(f"{root}/")
                for root in declared_roots
            ):
                allowed_files.add(name)
        unexpected = sorted(names - allowed_files)
        if unexpected:
            raise SystemExit(
                "ZIP に許可されていない member があります: "
                + ", ".join(unexpected),
            )
        scan_report = sanitizer.Report(label)
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            for name in sorted(names):
                raw = archive.read(name)
                body = raw.decode("utf-8", errors="ignore")
                if UNRESOLVED_TOKEN.search(body):
                    raise SystemExit(f"ZIP に未解決 token があります: {name}")
                if name == "manifest.json":
                    manifest_for_scan = manifest_for_sanitization(manifest)
                    body = json.dumps(manifest_for_scan, ensure_ascii=False)
                scan_path = temporary_root / name.replace("/", "_")
                scan_path.write_text(body, encoding="utf-8")
                sanitizer.scan_secrets(scan_path, scan_report)
        if scan_report.errors or scan_report.warnings:
            raise SystemExit(
                "ZIP content sanitization failed: "
                + "; ".join(scan_report.errors + scan_report.warnings),
            )
    return {
        "manifestId": manifest.get("id"),
        "name": (manifest.get("name") or {}).get("short"),
        "developerName": (manifest.get("developer") or {}).get("name"),
        "version": manifest.get("version"),
        "agentSkills": len(manifest.get("agentSkills") or []),
        "agentConnectors": len(manifest.get("agentConnectors") or []),
        "agentSkillFolders": [
            str(spec.get("folder")).removeprefix("./").strip("/")
            for spec in manifest.get("agentSkills") or []
        ],
        "sha256": hashlib.sha256(package_bytes).hexdigest(),
    }


def read_package(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"パッケージがありません: {path}")
    return read_package_bytes(path.read_bytes(), label=path.name)


def headers(*, allow_interactive: bool = False) -> dict[str, str]:
    from auth_helper import get_token  # noqa: PLC0415

    return {
        "Authorization": "Bearer "
        + get_token(
            BASE + "/.default",
            client_id=TOOLKIT_CLIENT_ID,
            allow_interactive=allow_interactive,
        ),
    }


def launch_info(
    title_id: str,
    *,
    allow_interactive: bool = False,
) -> dict[str, Any] | None:
    import requests  # noqa: PLC0415

    res = requests.get(
        f"{BASE}/catalog/v1/users/titles/{title_id}/launchInfo?{LAUNCH_QUERY}",
        headers=headers(allow_interactive=allow_interactive),
        timeout=60,
    )
    # 取り消し後は 404 ではなく 403「title is not acquired」が返る（実測）
    if res.status_code == 404 or (res.status_code == 403 and "not acquired" in res.text):
        return None
    if not res.ok:
        raise SystemExit(f"launchInfo → {res.status_code}: {res.text[:200]}")
    return res.json()


def summarize(info: dict[str, Any]) -> dict[str, Any]:
    elements = info.get("elementDefinitions") or {}
    return {
        "name": info.get("name"),
        "developerName": info.get("developerName"),
        "version": info.get("version"),
        "scope": info.get("scope"),
        "blockStatus": info.get("blockStatus"),
        "agentSkills": len(elements.get("agentSkills") or []),
        "agentConnectors": len(elements.get("agentConnectors") or []),
    }


def approve(args: argparse.Namespace, plan: dict[str, Any]) -> bool:
    digest = canonical_hash(plan)
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    print(f"PLAN_HASH={digest}")
    if not args.apply:
        print("DRY-RUN: 変更していません。適用時は --expected-hash と --apply を指定してください。")
        return False
    if args.expected_hash != digest:
        raise SystemExit("承認済み plan hash が一致しません。")
    return True


def write_evidence(path_value: str | None, value: dict[str, Any]) -> None:
    if not path_value:
        return
    path = Path(path_value)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        mode="w",
        encoding="utf-8",
        delete=False,
    ) as stream:
        stream.write(payload)
        temporary = Path(stream.name)
    temporary.replace(path)


def install(args: argparse.Namespace) -> None:
    import requests  # noqa: PLC0415

    package = Path(args.package)
    if not package.is_file():
        raise SystemExit(f"パッケージがありません: {package}")
    package_bytes = package.read_bytes()
    meta = read_package_bytes(package_bytes, label=package.name)
    plan = {"operation": "install-personal", "endpoint": f"{BASE}/dev/v1/users/packages", "package": meta}
    if not approve(args, plan):
        return
    h = headers(allow_interactive=args.allow_interactive)
    up = requests.post(f"{BASE}/dev/v1/users/packages", headers=h, timeout=120,
                       files={"package": (package.name, package_bytes, "application/zip")})
    if not up.ok:
        raise SystemExit(f"upload → {up.status_code}: {up.text[:300]}")
    acquired = requests.post(f"{BASE}/dev/v1/users/packages/acquisitions", headers=h, timeout=60,
                             json={"operationId": up.json()["operationId"]})
    if acquired.status_code not in (200, 202):
        raise SystemExit(f"acquire → {acquired.status_code}: {acquired.text[:300]}")
    status_id = acquired.json()["statusId"]
    result: dict[str, Any] = {}
    for _ in range(args.poll_attempts):
        status = requests.get(f"{BASE}/dev/v1/users/packages/status/{status_id}", headers=h, timeout=60)
        if status.status_code == 200:
            result = status.json()
            break
        if status.status_code != 202:
            raise SystemExit(f"status → {status.status_code}: {status.text[:300]}")
        time.sleep(3)
    title_id = result.get("titleId")
    if not title_id:
        raise SystemExit("インストールの完了を確認できませんでした（poll がタイムアウト）")
    info = launch_info(title_id, allow_interactive=args.allow_interactive)
    if info is None:
        raise SystemExit(f"launchInfo を読み戻せません: {title_id}")
    got = summarize(info)
    diff = [k for k in ("version", "developerName", "agentSkills", "agentConnectors") if got[k] != meta[k]]
    if diff or got["blockStatus"]:
        raise SystemExit(f"読み戻しがパッケージと一致しません: {diff} / blockStatus={got['blockStatus']}")
    evidence = {
        "status": "installed",
        "titleId": title_id,
        "package": meta,
        "launchInfo": got,
        "lifecycle": {
            "packaged": True,
            "installed": True,
            "enabled": None,
            "connected": None,
            "executed": None,
        },
    }
    write_evidence(args.evidence_out, evidence)
    print(json.dumps({"titleId": title_id, **got}, ensure_ascii=False, indent=2))
    print("✅ 自分だけにインストールしました。Cowork の Customize → Plugins で有効化し、Connect で同意してください")


def status(args: argparse.Namespace) -> None:
    info = launch_info(
        args.title_id,
        allow_interactive=args.allow_interactive,
    )
    installed = bool(info) and not bool((info or {}).get("blockStatus"))
    evidence = {
        "status": "installed" if installed else "not-installed-or-blocked",
        "titleId": args.title_id,
        "launchInfo": summarize(info) if info else None,
        "lifecycle": {
            "packaged": None,
            "installed": installed,
            "enabled": None,
            "connected": None,
            "executed": None,
        },
    }
    write_evidence(args.evidence_out, evidence)
    print(json.dumps(summarize(info), ensure_ascii=False, indent=2) if info else "インストールされていません")


def uninstall(args: argparse.Namespace) -> None:
    import requests  # noqa: PLC0415

    plan = {"operation": "uninstall-personal", "endpoint": f"{BASE}/catalog/v1/users/acquisitions/{args.title_id}"}
    if not approve(args, plan):
        return
    res = requests.delete(
        plan["endpoint"],
        headers=headers(allow_interactive=args.allow_interactive),
        timeout=60,
    )
    if res.status_code not in (200, 202, 204):
        raise SystemExit(f"uninstall → {res.status_code}: {res.text[:300]}")
    for _ in range(20):
        if (
            launch_info(
                args.title_id,
                allow_interactive=args.allow_interactive,
            )
            is None
        ):
            print("✅ アンインストールし、launchInfo が消えたことを確認しました")
            return
        time.sleep(3)
    raise SystemExit("アンインストール後も launchInfo が残っています")


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except AttributeError:
        pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p_install = commands.add_parser("install")
    p_install.add_argument("--package", required=True)
    p_install.add_argument("--poll-attempts", type=int, default=60)
    p_status = commands.add_parser("status")
    p_status.add_argument("--title-id", required=True)
    p_uninstall = commands.add_parser("uninstall")
    p_uninstall.add_argument("--title-id", required=True)
    for p in (p_install, p_uninstall):
        p.add_argument("--apply", action="store_true")
        p.add_argument("--expected-hash")
        p.add_argument("--allow-interactive", action="store_true")
    p_install.add_argument("--evidence-out")
    p_status.add_argument("--evidence-out")
    p_status.add_argument("--allow-interactive", action="store_true")
    args = parser.parse_args()
    {"install": install, "status": status, "uninstall": uninstall}[args.command](args)


if __name__ == "__main__":
    main()
