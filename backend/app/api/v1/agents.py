"""The agent registry as the signed-in organisation sees it."""

from typing import Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from sqlalchemy import select

from app.agents.about import ABOUT, BUILDERS, Part
from app.agents.registry import all_agents
from app.auth.access import require
from app.db import tenant_session
from app.models.tables import AgentRegistryEntry
from app.plugins.manifest import Installed, discover
from app.plugins.packs import PackError, load_pack
from app.plugins.service import agent_pack
from app.schemas.contracts import AgentMode, ApiModel

api = APIBlueprint("agents", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Agents")])


class AgentQuery(ApiModel):
    priority: Literal["P0", "P1", "P2"] | None = None
    enabled: bool | None = None


class BmadSkill(ApiModel):
    """The same agent as a skill in BMAD's format. In BMAD mode it takes its role from there."""

    skill: str
    title: str
    use_when: str


class Builder(ApiModel):
    name: str
    title: str
    does: str


class AgentItem(ApiModel):
    code: str
    name: str
    part: Part
    does: str
    when: str
    bmad: BmadSkill | None
    priority: str
    enabled: bool
    modes: list[AgentMode]
    prompt_version: str
    schema_version: str
    max_tools: list[str]


class AgentPage(ApiModel):
    items: list[AgentItem]
    bmad_pack: str | None  # the title of the installed agent pack
    bmad_on: bool
    builders: list[Builder]  # BMAD's own agents, which help to build OnduAI and never run in it
    next_cursor: str | None = None
    total: int


@api.get("/agents", summary="List the agents", responses={200: AgentPage}, security=[{"bearer": []}])
@require()
def list_agents(query: AgentQuery):
    services = current_app.extensions["onduai"]
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        pack = agent_pack(session, services.settings)
        rows = {(r.agent_code, r.prompt_version): r for r in session.scalars(select(AgentRegistryEntry))}
    in_pack = pack.usable.agents if pack else {}
    shown = pack or _first_pack(services.settings.plugin_dir)
    skills = _skills(shown)
    items = []
    for agent in all_agents().values():
        row = rows.get((agent.code, agent.prompt_version))
        if row is None or (query.priority and agent.priority != query.priority):
            continue
        if query.enabled is not None and row.enabled != query.enabled:
            continue
        items.append(
            AgentItem(
                code=agent.code,
                name=agent.name,
                part=ABOUT[agent.code].part,
                does=ABOUT[agent.code].does,
                when=ABOUT[agent.code].when,
                bmad=skills.get(agent.code),
                priority=agent.priority,
                enabled=row.enabled,
                modes=[m for m in agent.modes if m is AgentMode.NATIVE or agent.code in in_pack],
                prompt_version=agent.prompt_version,
                schema_version=agent.schema_version,
                # A tenant may narrow an agent's tools but never widen them.
                max_tools=sorted(agent.max_tools & set(row.tool_allowlist)),
            )
        )
    return AgentPage(
        items=items,
        total=len(items),
        bmad_pack=shown.usable.title if shown else None,
        bmad_on=pack is not None,
        builders=[Builder(name=b.name, title=b.title, does=b.does) for b in BUILDERS],
    ).model_dump(mode="json", by_alias=True)


def _first_pack(plugin_dir: str) -> Installed | None:
    """Shown before an admin turns it on, so people can read what they would get."""
    packs = (p for p in discover(plugin_dir).values() if p.manifest and p.manifest.kind == "AGENT_PACK")
    return next(packs, None)


def _skills(pack: Installed | None) -> dict[str, BmadSkill]:
    try:
        skills = load_pack(pack) if pack else {}
    except (PackError, OSError, UnicodeDecodeError):
        return {}
    found = {}
    for code, skill in skills.items():
        title, _, use = skill.description.partition(". ")
        found[code] = BmadSkill(skill=skill.name, title=title.removeprefix("The "), use_when=use or skill.description)
    return found
