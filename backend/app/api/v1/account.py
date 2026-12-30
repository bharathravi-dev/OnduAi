"""Demo sign-in and the current user."""

import uuid

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag

from app.api.errors import ApiError
from app.auth.access import Role, require
from app.db import tenant_session
from app.plugins.service import agent_pack
from app.providers.catalog import PROVIDERS
from app.schemas.contracts import AgentMode, ApiModel, RunMode
from app.services.model_settings import effective

api = APIBlueprint("account", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Account")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]


class DemoSignIn(ApiModel):
    role: Role


class DemoToken(ApiModel):
    access_token: str
    token_type: str = "Bearer"  # noqa: S105


class RunLimits(ApiModel):
    max_companies: int
    max_tool_calls: int
    max_seconds: int
    max_tokens: int
    max_cost_usd: float


class ModelInUse(ApiModel):
    title: str
    model_id: str
    sample: bool  # canned answers, no model
    local: bool


class Me(ApiModel):
    user_id: uuid.UUID
    organisation_id: uuid.UUID
    display_name: str
    role: Role
    mode: RunMode
    agent_modes: list[AgentMode]  # BMAD only while an agent pack is on
    run_limits: RunLimits
    model: ModelInUse
    live_problem: str | None  # why no live search can start yet


@api.post("/auth/demo", summary="Sign in as a demo user (on this computer only)", responses={200: DemoToken})
def demo_sign_in(body: DemoSignIn):
    services = current_app.extensions["onduai"]
    if services.settings.auth_mode != "fixture":
        raise ApiError(404, "Not found")
    token = services.tokens.issue_fixture_token(f"{services.settings.demo_prefix}|{body.role.lower()}")
    return DemoToken(access_token=token).model_dump(mode="json", by_alias=True)


@api.get("/me", summary="The signed-in user", responses={200: Me}, security=BEARER)
@require()
def me():
    actor = g.actor
    services = current_app.extensions["onduai"]
    settings = services.settings
    with tenant_session(services.engine, actor.organisation_id) as session:
        pack = agent_pack(session, settings)
        settings = effective(session, settings)
    return Me(
        user_id=actor.user_id,
        organisation_id=actor.organisation_id,
        display_name=actor.display_name,
        role=actor.role,
        mode=RunMode(settings.data_mode.upper()),
        agent_modes=[AgentMode.NATIVE, AgentMode.BMAD] if pack else [AgentMode.NATIVE],
        run_limits=RunLimits(
            max_companies=settings.max_companies,
            max_tool_calls=settings.max_run_tool_calls,
            max_seconds=settings.run_seconds,
            max_tokens=settings.run_tokens,
            max_cost_usd=settings.max_run_cost_usd,
        ),
        model=ModelInUse(
            title=PROVIDERS[settings.model_provider].title,
            model_id=settings.model_id,
            sample=settings.model_provider == "fixture",
            local=settings.is_local_model,
        ),
        live_problem=settings.not_ready(),
    ).model_dump(mode="json", by_alias=True)
