"""Deterministically activate a named, shipped Agent Skill before a model turn."""

from __future__ import annotations

from pathlib import Path

MAX_SKILLS_PER_TURN = 2
MAX_SKILL_BYTES = 200_000


def skill_catalog(directories: list[Path]) -> dict[str, str]:
    result: dict[str, str] = {}
    for directory in directories:
        for path in sorted(directory.glob("*/SKILL.md")):
            body = path.read_text(encoding="utf-8-sig")
            description = next((line.partition(":")[2].strip() for line in body.splitlines()
                                if line.startswith("description:")), "")
            result[path.parent.name] = description[:1200]
    return result


def requested_skills(message: str, directories: list[Path]) -> list[tuple[str, Path]]:
    from .semantic_intent import current_intent
    intent = current_intent()
    if intent is None:
        return []
    selected: list[tuple[str, Path]] = []
    for directory in directories:
        if not directory.is_dir():
            continue
        for entry in sorted(directory.glob("*/SKILL.md")):
            name = entry.parent.name
            body = entry.read_text(encoding="utf-8-sig")
            if name in intent.skills:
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
