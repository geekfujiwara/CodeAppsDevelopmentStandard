#!/usr/bin/env python3
"""Validate Cowork-distribution SKILL.md frontmatter before packaging."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

ALLOWED_TOP_LEVEL = {
    "name",
    "description",
    "license",
    "metadata",
    "compatibility",
}
REQUIRED_TOP_LEVEL = {"name", "description"}
TOP_LEVEL_KEY = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(?:\s|$)")
FOLDER_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_frontmatter_text(
    text: str,
) -> tuple[dict[str, object], list[str]]:
    errors: list[str] = []
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}, ["frontmatter must start with '---'"]
    try:
        closing = next(
            index
            for index, line in enumerate(lines[1:], start=1)
            if line.strip() == "---"
        )
    except StopIteration:
        return {}, ["frontmatter has no closing '---'"]
    seen: set[str] = set()
    for number, line in enumerate(lines[1:closing], start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[:1].isspace():
            continue
        match = TOP_LEVEL_KEY.match(line)
        if match is None:
            errors.append(f"line {number}: invalid top-level YAML entry")
            continue
        key = match.group(1)
        if key in seen:
            errors.append(f"line {number}: duplicate top-level key '{key}'")
        seen.add(key)
    raw_document = "\n".join(lines[1:closing])
    try:
        parsed = yaml.safe_load(raw_document) or {}
    except yaml.YAMLError as error:
        return {}, [f"invalid YAML: {error}"]
    if not isinstance(parsed, dict):
        return {}, ["frontmatter must be a YAML mapping"]
    values = {
        str(key): value
        for key, value in parsed.items()
    }
    unexpected = sorted(set(values) - ALLOWED_TOP_LEVEL)
    if unexpected:
        errors.append(
            "unsupported top-level fields: " + ", ".join(unexpected)
        )
    missing = sorted(REQUIRED_TOP_LEVEL - set(values))
    if missing:
        errors.append("missing top-level fields: " + ", ".join(missing))
    return values, errors


def parse_frontmatter(path: Path) -> tuple[dict[str, object], list[str]]:
    return parse_frontmatter_text(path.read_text(encoding="utf-8-sig"))


def validate_skill(path: Path) -> list[str]:
    values, errors = parse_frontmatter(path)
    expected = path.parent.name
    name_value = values.get("name")
    actual = name_value.strip() if isinstance(name_value, str) else ""
    if not FOLDER_NAME.fullmatch(expected):
        errors.append(f"folder name is not kebab-case: {expected}")
    if not actual:
        errors.append("name must be a non-empty string")
    elif actual != expected:
        errors.append(
            f"frontmatter name '{actual}' does not match folder '{expected}'"
        )
    description_value = values.get("description")
    description = (
        description_value.strip()
        if isinstance(description_value, str)
        else ""
    )
    if not description:
        errors.append("description must be a non-empty string")
    return errors


def validate_skills_root(root: Path) -> int:
    if not root.is_dir():
        print(f"ERROR: skills directory not found: {root}", file=sys.stderr)
        return 1
    paths = sorted(root.glob("*/SKILL.md"))
    if not paths:
        print(f"ERROR: no skills found below: {root}", file=sys.stderr)
        return 1
    failed = False
    for path in paths:
        for error in validate_skill(path):
            failed = True
            print(f"ERROR: {path}: {error}", file=sys.stderr)
    if failed:
        return 1
    print(f"[OK] Cowork skill frontmatter: {len(paths)} skill(s)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills", type=Path, required=True)
    args = parser.parse_args()
    return validate_skills_root(args.skills.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
