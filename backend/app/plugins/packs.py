"""Agent packs: one skill folder for each agent, in the open Agent Skills format that BMAD v7 uses.

A pack holds instructions and reference text only. Anything that could run, add a tool or change the
instructions while they load is refused.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

from app.agents.registry import get_agent
from app.plugins.manifest import Installed

ALLOWED_FIELDS = frozenset({"name", "description", "license", "compatibility", "metadata", "allowed-tools"})
CORE = ("AG-001", "AG-002", "AG-004", "AG-005", "AG-006", "AG-008", "AG-009", "AG-011")
MAX_TEXT = 20_000  # characters of instructions; all of it is paid for on every call


class PackError(ValueError):
    pass


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    instructions: str
    references: dict[str, str]


def load_pack(installed: Installed) -> dict[str, Skill]:
    return {code: load_skill(installed.path / folder, code) for code, folder in installed.usable.agents.items()}


def load_skill(folder: Path, code: str) -> Skill:
    where = f"{code} ({folder.name})"
    try:
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
        opening, head, body = text.split("---\n", 2)
        fields = yaml.safe_load(head)
    except (OSError, ValueError, yaml.YAMLError):
        raise PackError(f"{where}: SKILL.md is missing or has no valid front matter") from None
    if opening or not isinstance(fields, dict) or not isinstance(fields.get("description"), str):
        raise PackError(f"{where}: SKILL.md needs a name and a description")
    if len(fields["description"]) > 1024:
        raise PackError(f"{where}: the description is too long")
    if fields.get("name") != folder.name:
        raise PackError(f"{where}: the skill's name must be its folder's name")
    if extra := sorted(set(fields) - ALLOWED_FIELDS):
        raise PackError(f"{where}: fields not allowed: {', '.join(map(str, extra))}")
    metadata = fields.get("metadata") or {}
    if not isinstance(metadata, dict) or any(str(k).startswith("adk") for k in metadata):
        raise PackError(f"{where}: metadata may not change how the skill runs")
    tools = set(str(fields.get("allowed-tools") or "").split())
    if more := sorted(tools - get_agent(code).max_tools):
        raise PackError(f"{where}: this agent may never use {', '.join(more)}")
    references = {}
    for file in sorted(p for p in folder.rglob("*") if p.is_file() and p.name != ".DS_Store"):
        place = file.relative_to(folder).as_posix()
        if place == "SKILL.md":
            continue
        if not place.startswith("references/") or file.suffix != ".md":
            raise PackError(f"{where}: {place} is not allowed; a skill has SKILL.md and references/*.md only")
        references[place.removeprefix("references/")] = file.read_text(encoding="utf-8")
    if len(body) + sum(map(len, references.values())) > MAX_TEXT:
        raise PackError(f"{where}: the text is too long")
    if not body.strip():
        raise PackError(f"{where}: SKILL.md has no instructions")
    return Skill(folder.name, fields["description"], body.strip(), references)
