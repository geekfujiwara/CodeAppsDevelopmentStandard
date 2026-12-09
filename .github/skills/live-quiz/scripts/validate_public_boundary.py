"""Validate that a live-quiz skill or generated tree contains no private source values."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass

GUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
AZURE_HOST_RE = re.compile(
    r"https://[a-z0-9][a-z0-9.-]{1,80}\.(?:azurefd|azurewebsites|blob\.core\.windows|queue\.core\.windows|service\.signalr)\.net\b",
    re.IGNORECASE,
)
TOKEN_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
SECRET_RE = re.compile(
    r"(?:client[_-]?secret|access[_-]?token|refresh[_-]?token)\s*[:=]\s*[\"'][^${\s\"']{12,}[\"']",
    re.IGNORECASE,
)
ALLOWED_GUIDS = {
    "00000000-0000-0000-0000-000000000000",
    "00000000-0000-0000-0000-000000000001",
    "11111111-2222-3333-4444-555555555555",
    "b7e6dc6d-f1e8-4753-8033-0f276bb0955b",
}
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "example.invalid", "contoso.com"}
IGNORED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "dist", "coverage", "playwright-report",
    "test-results", "__pycache__", ".live-quiz-local",
}
IGNORED_FILES = {".env", ".auth_record.json", "auth-helper.json", "auth_helper.json"}
TEXT_SUFFIXES = {
    ".md", ".py", ".ps1", ".json", ".jsonc", ".ts", ".tsx", ".js", ".mjs",
    ".css", ".html", ".bicep", ".yml", ".yaml", ".example", ".gitignore",
}
FORBIDDEN_TERMS = (
    re.compile(r"\bS" + r"TU-?Quiz\b", re.IGNORECASE),
    re.compile(r"\bIgn" + r"ite 2026\b", re.IGNORECASE),
    re.compile(r"\bM365" + r"CPI\d+\b", re.IGNORECASE),
    re.compile(r"\bgeekfu" + r"jiwara\.com\b", re.IGNORECASE),
    re.compile(r"\bSukiy" + r"aki Beef\b", re.IGNORECASE),
    re.compile(r"\bTon" + r"katsu Umami\b", re.IGNORECASE),
    re.compile(r"\bHino" + r"deya\b", re.IGNORECASE),
)


def is_ignored(path: Path, relative: Path) -> bool:
    return (
        any(part in IGNORED_DIRS for part in relative.parts)
        or path.name in IGNORED_FILES
        or (path.name.startswith(".env.") and path.name != ".env.example")
    )


def scan_text(path: Path, text: str, *, generated: bool) -> list[str]:
    findings: list[str] = []
    for index, line in enumerate(text.splitlines(), 1):
        prefix = f"{path}:{index}"
        for forbidden in FORBIDDEN_TERMS:
            if forbidden.search(line):
                findings.append(f"{prefix}: event-specific source term")
        for value in GUID_RE.findall(line):
            if value.lower() not in ALLOWED_GUIDS:
                findings.append(f"{prefix}: real-looking GUID {value}")
        for value in EMAIL_RE.findall(line):
            allowed = any(value.lower().endswith(f"@{domain}") for domain in ALLOWED_EMAIL_DOMAINS)
            if not allowed:
                findings.append(f"{prefix}: real-looking email {value}")
        if AZURE_HOST_RE.search(line):
            findings.append(f"{prefix}: concrete Azure host")
        if SECRET_RE.search(line):
            findings.append(f"{prefix}: secret-like assignment")
        if generated and TOKEN_RE.search(line):
            findings.append(f"{prefix}: unresolved scaffold token")
    return findings


def scan_tree(root: Path, *, generated: bool) -> list[str]:
    findings: list[str] = []
    if not root.is_dir():
        return [f"{root}: directory not found"]
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if is_ignored(path, relative) or (path.suffix not in TEXT_SUFFIXES and path.name != ".gitignore"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{relative.as_posix()}: non-UTF-8 text asset must not be published")
            continue
        findings.extend(scan_text(relative, text, generated=generated))
    return findings


def tracked_files(root: Path) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files"], check=True, capture_output=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def validate(root: Path, *, generated: bool, check_tracked: bool) -> list[str]:
    findings = scan_tree(root, generated=generated)
    if check_tracked:
        for name in tracked_files(root):
            base = Path(name).name
            if name.endswith(".env") or base in IGNORED_FILES or "/node_modules/" in name:
                findings.append(f"{name}: private/generated file is tracked")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="skill directory or generated project root")
    parser.add_argument("--generated", action="store_true", help="Also reject unresolved scaffold tokens")
    parser.add_argument("--tracked", action="store_true", help="Reject tracked private/cache files")
    parser.add_argument("--json", action="store_true", help="Print a JSON result")
    args = parser.parse_args(argv)
    findings = validate(args.root.resolve(), generated=args.generated, check_tracked=args.tracked)
    if args.json:
        print(json.dumps({"ok": not findings, "findings": findings}, ensure_ascii=False))
    elif findings:
        for finding in findings:
            print(f"ERROR: {finding}")
    else:
        print(f"OK: {args.root} contains no private live-quiz values.")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
