"""Check plugins and switch them on or off for one organisation.

What was approved is remembered with a digest of the folder. If a file changes later, the plugin is off
again until an admin has looked at it.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.auth.access import Actor
from app.config import Settings
from app.models.tables import Plugin
from app.plugins.manifest import Installed, discover, find
from app.plugins.mcp_source import McpSource, sample_arguments
from app.plugins.packs import CORE, PackError, load_pack
from app.services.audit import record
from app.tools.contracts import TOOLS, ToolError

SWITCHABLE = ("AGENT_PACK", "TOOL")  # a model or embedding is chosen in .env, because it can cost money


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


def run_checks(installed: Installed) -> list[Check]:
    """The contract tests. A tool plugin's server is really called, with sample arguments."""
    manifest = installed.manifest
    if manifest is None:
        return [Check("The manifest is valid", False, installed.problem or "")]
    checks = [Check("The manifest is valid", True, f"{manifest.title} {manifest.version}")]
    if manifest.kind == "AGENT_PACK":
        try:
            skills = load_pack(installed)
            checks.append(Check("Every skill is safe to load", True, f"{len(skills)} skills, text only"))
        except (PackError, OSError, UnicodeDecodeError) as exc:
            checks.append(Check("Every skill is safe to load", False, str(exc)[:300]))
        missing = [code for code in CORE if code not in manifest.agents]
        checks.append(
            Check("All core agents are included", not missing, "Missing: " + ", ".join(missing) if missing else "")
        )
    if manifest.kind == "TOOL":
        source = McpSource(installed)
        try:
            absent = sorted(source.tools - source.offered())
        except ToolError as exc:
            return [*checks, Check("The plugin's server answers", False, exc.message)]
        checks.append(
            Check("The plugin's server answers", not absent, "Not offered: " + ", ".join(absent) if absent else "")
        )
        for tool in sorted(source.tools) if not absent else []:
            checks.append(_try(source, tool))
    return checks


def _try(source: McpSource, tool: str) -> Check:
    name = f"{tool} returns the standard format"
    args = TOOLS[tool][0].model_validate(sample_arguments(tool, sorted(source.allowed_domains)[0]))
    try:
        result = source.run(None, tool, args)
        return Check(name, True, f"Results: {len(result.sources)}")
    except ToolError as exc:
        if tool == "fetch_webpage" and exc.message == "The page was not found":  # a site need not have a front page
            return Check(name, True, "No page at the sample address")
        return Check(name, False, exc.message)


def listing(session: Session, settings: Settings) -> list[tuple[Installed, Plugin | None]]:
    """Every plugin folder with its saved state. A plugin that is on but whose folder is gone is listed too."""
    rows = list(session.scalars(select(Plugin).order_by(Plugin.enabled, Plugin.updated_at)))
    saved = {row.name: row for row in rows}  # the one that is on comes last and wins
    found = discover(settings.plugin_dir)
    for row in rows:
        if row.enabled and row.name not in found:
            found[row.name] = Installed(row.name, Path(row.name), "", None, "The plugin's folder is missing")
    return [(installed, saved.get(name)) for name, installed in sorted(found.items())]


def is_on(installed: Installed, row: Plugin | None) -> bool:
    return row is not None and row.enabled and installed.manifest is not None and _digest(row) == installed.digest


def changed(installed: Installed, row: Plugin | None) -> bool:
    return row is not None and row.enabled and _digest(row) != installed.digest


def switch_on(session: Session, actor: Actor, installed: Installed, checks: list[Check], reason: str) -> Plugin:
    """The caller ran the checks before opening the transaction, because a plugin's server may be slow."""
    manifest = installed.manifest
    if manifest is None or not all(c.passed for c in checks):
        failed = next((c for c in checks if not c.passed), None)
        raise ApiError(409, f"The plugin did not pass its tests: {failed.name if failed else 'unknown'}")
    if manifest.kind not in SWITCHABLE:
        raise ApiError(409, "This plugin is chosen in the server's .env file, not here")
    # One change at a time for this organisation, so two packs can never be switched on together.
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"plugins:{actor.organisation_id}"})
    if manifest.kind == "AGENT_PACK":
        other = session.scalars(
            select(Plugin.name).where(Plugin.kind == "AGENT_PACK", Plugin.enabled, Plugin.name != manifest.name)
        ).first()
        if other:
            raise ApiError(409, f"Only one agent pack can be on. Turn off {other} first")
    session.execute(update(Plugin).where(Plugin.name == manifest.name).values(enabled=False))
    values: dict[str, Any] = {
        "kind": manifest.kind,
        "manifest": {"digest": installed.digest, "manifest": manifest.model_dump(mode="json", by_alias=True)},
        "tests_passed_at": datetime.now(UTC),
        "enabled": True,
        "enabled_by": actor.user_id,
    }
    plugin_id = session.execute(
        insert(Plugin)
        .values(organisation_id=actor.organisation_id, name=manifest.name, version=manifest.version, **values)
        .on_conflict_do_update(index_elements=["organisation_id", "name", "version"], set_=values)
        .returning(Plugin.id)
    ).scalar_one()
    record(
        session,
        actor,
        "ENABLE_PLUGIN",
        "plugin",
        plugin_id,
        {"name": manifest.name, "version": manifest.version, "digest": installed.digest, "reason": reason},
    )
    return session.get_one(Plugin, plugin_id, populate_existing=True)


def switch_off(session: Session, actor: Actor, name: str, reason: str) -> None:
    """Works even when the folder is gone.

    Runs stop asking a data source at their next call. A run that has already loaded its agents finishes with them.
    """
    ids: list[uuid.UUID] = list(
        session.scalars(
            update(Plugin).where(Plugin.name == name, Plugin.enabled).values(enabled=False).returning(Plugin.id)
        )
    )
    for plugin_id in ids:
        record(session, actor, "DISABLE_PLUGIN", "plugin", plugin_id, {"name": name, "reason": reason})


def in_use(session: Session, settings: Settings, kind: str) -> list[Installed]:
    """Plugins of one kind that are on and unchanged since they were approved."""
    rows = session.scalars(select(Plugin).where(Plugin.enabled, Plugin.kind == kind).order_by(Plugin.name))
    pairs = [(find(settings.plugin_dir, row.name), row) for row in rows]
    return [i for i, row in pairs if i and i.manifest and i.manifest.version == row.version and is_on(i, row)]


def agent_pack(session: Session, settings: Settings) -> Installed | None:
    return next(iter(in_use(session, settings, "AGENT_PACK")), None)


def stamp(installed: Installed) -> dict[str, str]:
    """What a run remembers, so its result can be traced to the exact files."""
    return {"name": installed.name, "version": installed.usable.version, "digest": installed.digest}


def _digest(row: Plugin) -> str | None:
    return row.manifest.get("digest")
