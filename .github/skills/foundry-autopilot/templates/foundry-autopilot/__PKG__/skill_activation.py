"""Deterministically activate a named, shipped Agent Skill before a model turn."""

from __future__ import annotations

import re
from pathlib import Path

MAX_SKILLS_PER_TURN = 2
MAX_SKILL_BYTES = 200_000


def requested_skills(message: str, directories: list[Path]) -> list[tuple[str, Path]]:
    selected: list[tuple[str, Path]] = []
    for directory in directories:
        if not directory.is_dir():
            continue
        for entry in sorted(directory.glob("*/SKILL.md")):
            name = entry.parent.name
            body = entry.read_text(encoding="utf-8-sig")
            explicit = re.search(
                rf"(?<![a-z0-9-]){re.escape(name)}(?![a-z0-9-])", message, re.I
            )
            triggers = skill_triggers(body)
            matched = any(trigger.casefold() in message.casefold() for trigger in triggers)
            if explicit or matched:
                selected.append((name, entry))
    unique: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for name, path in selected:
        if name not in seen:
            seen.add(name)
            unique.append((name, path))
    if len(unique) > MAX_SKILLS_PER_TURN:
        raise ValueError(f"Only {MAX_SKILLS_PER_TURN} named Agent Skills can be activated per turn.")
    return unique


def skill_triggers(body: str) -> list[str]:
    if not body.startswith("---"):
        return []
    frontmatter = body.split("---", 2)[1]
    triggers: list[str] = []
    in_triggers = False
    for line in frontmatter.splitlines():
        if not line.strip():
            continue
        if line == "triggers:":
            in_triggers = True
            continue
        if in_triggers and line.startswith("  - "):
            value = line.removeprefix("  - ").strip().strip("'\"")
            if value:
                triggers.append(value)
            continue
        if in_triggers and not line.startswith(" "):
            break
    return triggers


def activate_requested(message: str, directories: list[Path]) -> tuple[str, list[str]]:
    names: list[str] = []
    blocks: list[str] = []
    for name, path in requested_skills(message, directories):
        data = path.read_bytes()
        if not data or len(data) > MAX_SKILL_BYTES:
            raise ValueError(f"Agent Skill {name} is empty or too large.")
        body = data.decode("utf-8-sig")
        names.append(name)
        blocks.append(f'<AGENT_SKILL name="{name}">\n{body}\n</AGENT_SKILL>')
    return ("\n\n".join(blocks), names)
