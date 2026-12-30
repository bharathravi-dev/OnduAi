"""Plugins: what is installed, its tests, and switching it on or off. Only an admin may change anything."""

from typing import Annotated, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field

from app.api.errors import ApiError
from app.auth.access import Role, require
from app.config import Settings
from app.db import tenant_session
from app.models.tables import Plugin
from app.plugins.manifest import Installed, find
from app.plugins.service import Check, changed, is_on, listing, run_checks, switch_off, switch_on
from app.schemas.contracts import ApiModel
from app.services.model_settings import effective

api = APIBlueprint("plugins", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Plugins")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]


class PluginOut(ApiModel):
    name: str
    title: str
    description: str
    version: str | None
    kind: Literal["AGENT_PACK", "TOOL", "MODEL", "EMBEDDING"] | None
    # ON and OFF are the admin's choice. CHANGED: a file changed after approval, so it is not used.
    # BROKEN: it cannot be read. SERVER_ON and SERVER_OFF: chosen in the server's .env file.
    state: Literal["ON", "OFF", "CHANGED", "BROKEN", "SERVER_ON", "SERVER_OFF"]
    switched_on: bool
    problem: str | None
    agents: list[str]
    tools: list[str]
    sites: list[str]
    tested_at: AwareDatetime | None


class PluginList(ApiModel):
    items: list[PluginOut]


class CheckOut(ApiModel):
    name: str
    passed: bool
    detail: str


class CheckResult(ApiModel):
    passed: bool
    checks: list[CheckOut]


class PluginPath(ApiModel):
    name: Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=60)]


class Switch(ApiModel):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


@api.get("/plugins", summary="Installed plugins", responses={200: PluginList}, security=BEARER)
@require()
def plugins():
    return _all()


@api.post("/plugins/<string:name>/check", summary="Run a plugin's tests", responses={200: CheckResult}, security=BEARER)
@require(Role.ADMIN)
def check(path: PluginPath):
    checks = run_checks(_installed(path.name))
    return CheckResult(passed=all(c.passed for c in checks), checks=[_check(c) for c in checks]).model_dump(
        mode="json", by_alias=True
    )


@api.post("/plugins/<string:name>/enable", summary="Test and turn on", responses={200: PluginList}, security=BEARER)
@require(Role.ADMIN)
def enable(path: PluginPath, body: Switch):
    installed = _installed(path.name)
    checks = run_checks(installed)
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        switch_on(session, g.actor, installed, checks, body.reason)
    return _all()


@api.post("/plugins/<string:name>/disable", summary="Turn off", responses={200: PluginList}, security=BEARER)
@require(Role.ADMIN)
def disable(path: PluginPath, body: Switch):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        switch_off(session, g.actor, path.name, body.reason)
    return _all()


def _installed(name: str) -> Installed:
    installed = find(current_app.extensions["onduai"].settings.plugin_dir, name)
    if installed is None:
        raise ApiError(404, "The plugin was not found")
    return installed


def _all() -> dict:
    services = current_app.extensions["onduai"]
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        settings = effective(session, services.settings)
        items = [_plugin(installed, row, settings) for installed, row in listing(session, services.settings)]
    return PluginList(items=items).model_dump(mode="json", by_alias=True)


def _check(check: Check) -> CheckOut:
    return CheckOut(name=check.name, passed=check.passed, detail=check.detail)


def _plugin(installed: Installed, row: Plugin | None, settings: Settings) -> PluginOut:
    manifest = installed.manifest
    state = "ON" if is_on(installed, row) else "CHANGED" if changed(installed, row) else "OFF"
    if manifest is None:
        state = "BROKEN"
    elif manifest.model:
        state = "SERVER_ON" if manifest.model.provider == settings.model_provider else "SERVER_OFF"
    elif manifest.embedding:
        chosen = (settings.embedding_model, settings.embedding_dimension)
        state = "SERVER_ON" if (manifest.embedding.model, manifest.embedding.dimension) == chosen else "SERVER_OFF"
    return PluginOut(
        name=installed.name,
        title=manifest.title if manifest else installed.name,
        description=manifest.description if manifest else "",
        version=manifest.version if manifest else None,
        kind=manifest.kind if manifest else None,
        state=state,
        switched_on=row is not None and row.enabled,
        problem=installed.problem,
        agents=sorted(manifest.agents) if manifest else [],
        tools=manifest.tools if manifest else [],
        sites=manifest.server.domains if manifest and manifest.server else [],
        tested_at=row.tests_passed_at if row else None,
    )
