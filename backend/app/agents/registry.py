"""The agent registry: the only place the application looks up an agent."""

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app.schemas.contracts import AgentMode

PROMPT_VERSION = "v1"
SCHEMA_VERSION = "v1"
_PROMPTS = Path(__file__).resolve().parents[1] / "prompts" / PROMPT_VERSION


@dataclass(frozen=True)
class AgentDefinition:
    code: str
    name: str
    priority: str
    max_tools: frozenset[str]
    modes: tuple[AgentMode, ...] = (AgentMode.NATIVE, AgentMode.BMAD)  # BMAD also needs an agent pack that is on
    prompt_version: str = PROMPT_VERSION
    schema_version: str = SCHEMA_VERSION

    @property
    def common_prompt(self) -> str:
        return (_PROMPTS / "common.txt").read_text(encoding="utf-8")

    @property
    def system_prompt(self) -> str:
        return self.common_prompt + "\n" + (_PROMPTS / f"{self.code}.txt").read_text(encoding="utf-8")


class UnknownAgent(LookupError):
    pass


@cache
def all_agents() -> dict[str, AgentDefinition]:
    raw = json.loads((Path(__file__).parent / "agents.json").read_text(encoding="utf-8"))
    return {a["code"]: AgentDefinition(a["code"], a["name"], a["priority"], frozenset(a["maxTools"])) for a in raw}


def get_agent(code: str) -> AgentDefinition:
    try:
        return all_agents()[code]
    except KeyError:
        raise UnknownAgent(code) from None
