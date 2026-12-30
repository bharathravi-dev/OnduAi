"""The AI model: what can be chosen, the locked keys, the connection test and the choice. For admins only."""

from typing import Annotated, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field, StringConstraints

from app.api.errors import ApiError
from app.auth.access import Role, require
from app.db import tenant_session
from app.providers.catalog import PROVIDERS
from app.providers.probe import Result, probe
from app.schemas.contracts import ApiModel
from app.services import model_settings as service

api = APIBlueprint("model_settings", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="AI model")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
ProviderId = Literal["fixture", "ollama", "local-server", "huggingface", "claude", "gemini", "openai"]
ModelId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$", max_length=200)]
Price = Annotated[float, Field(ge=0, le=1_000)]


class KnownPrice(ApiModel):
    model_id: str
    input_usd_per_million: float
    output_usd_per_million: float


class ProviderOut(ApiModel):
    id: ProviderId
    title: str
    about: str
    local: bool
    needs_key: bool
    # SAVED: an admin saved one here. SERVER: it is in the server's environment. A key is never sent to the browser.
    key: Literal["SAVED", "SERVER", "MISSING", "UNREADABLE"] | None
    key_saved_at: AwareDatetime | None
    key_page: str | None
    price_page: str | None
    default_model: str
    default_address: str
    known_prices: list[KnownPrice]


class ChosenModel(ApiModel):
    provider: ProviderId
    title: str
    model_id: str
    base_url: str
    context_tokens: int
    input_usd_per_million: float
    output_usd_per_million: float
    max_run_cost_usd: float
    local: bool
    chosen_at: AwareDatetime | None  # none: it comes from the server's environment


class ModelSettingsOut(ApiModel):
    current: ChosenModel
    providers: list[ProviderOut]
    can_save_keys: bool
    live_data: bool
    live_problem: str | None  # why no live search can start yet
    search_model: str


class ProviderPath(ApiModel):
    provider: ProviderId


class NewKey(ApiModel):
    key: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[\x21-\x7e]+$", max_length=500)] = Field(
        min_length=8, repr=False
    )


class ModelTry(ApiModel):
    provider: ProviderId
    model_id: ModelId | Literal[""] = ""  # empty: only list the models
    base_url: Annotated[str, Field(max_length=200)] = ""
    context_tokens: Annotated[int, Field(ge=4_096, le=262_144)] | None = None


class ModelChoice(ModelTry):
    input_usd_per_million: Price = 0
    output_usd_per_million: Price = 0
    max_run_cost_usd: Annotated[float, Field(ge=0, le=100)] = 0


class ModelCheck(ApiModel):
    name: str
    passed: bool
    detail: str


class ModelTest(ApiModel):
    passed: bool
    checks: list[ModelCheck]
    models: list[str]


class ModelChosen(ApiModel):
    saved: bool  # false: the test failed, and the earlier model stays
    test: ModelTest
    settings: ModelSettingsOut


@api.get("/model-settings", summary="The AI model in use", responses={200: ModelSettingsOut}, security=BEARER)
@require(Role.ADMIN)
def model_settings():
    return _out().model_dump(mode="json", by_alias=True)


@api.put(
    "/model-settings/keys/<string:provider>",
    summary="Save an API key. It is locked and never shown again",
    responses={200: ModelSettingsOut},
    security=BEARER,
)
@require(Role.ADMIN)
def save_key(path: ProviderPath, body: NewKey):
    if not PROVIDERS[path.provider].key_field:
        raise ApiError(422, f"{PROVIDERS[path.provider].title} needs no key")
    services = current_app.extensions["onduai"]
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        service.save_key(session, g.actor, services.settings, path.provider, body.key)
    return _out().model_dump(mode="json", by_alias=True)


@api.delete(
    "/model-settings/keys/<string:provider>",
    summary="Remove a saved API key",
    responses={200: ModelSettingsOut},
    security=BEARER,
)
@require(Role.ADMIN)
def remove_key(path: ProviderPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        service.remove_key(session, g.actor, path.provider)
    return _out().model_dump(mode="json", by_alias=True)


@api.post(
    "/model-settings/test",
    summary="Try a model without choosing it. Without a model it lists the ones there are",
    responses={200: ModelTest},
    security=BEARER,
)
@require(Role.ADMIN)
def try_model(body: ModelTry):
    services = current_app.extensions["onduai"]
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        chosen = service.proposed(
            session, services.settings, body.provider, body.model_id, body.base_url, body.context_tokens
        )
    return _test(probe(chosen)).model_dump(mode="json", by_alias=True)


@api.post(
    "/model-settings",
    summary="Test a model and use it for new runs",
    responses={200: ModelChosen},
    security=BEARER,
)
@require(Role.ADMIN)
def choose_model(body: ModelChoice):
    services = current_app.extensions["onduai"]
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        chosen = service.proposed(
            session,
            services.settings,
            body.provider,
            body.model_id,
            body.base_url,
            body.context_tokens,
            (body.input_usd_per_million, body.output_usd_per_million),
            body.max_run_cost_usd,
        )
    service.check_costs(chosen)
    result = probe(chosen)  # outside a transaction, because it can take a minute
    if result.passed:
        with tenant_session(services.engine, g.actor.organisation_id) as session:
            service.choose(session, g.actor, chosen)
    return ModelChosen(saved=result.passed, test=_test(result), settings=_out()).model_dump(mode="json", by_alias=True)


def _test(result: Result) -> ModelTest:
    checks = [ModelCheck(name=name, passed=passed, detail=detail) for name, passed, detail in result.checks]
    return ModelTest(passed=result.passed, checks=checks, models=result.models[:500])


def _out() -> ModelSettingsOut:
    services = current_app.extensions["onduai"]
    base = services.settings
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        row, keys = service.latest(session), service.saved_keys(session)
        settings = service.effective(session, base)
    providers = []
    for p in PROVIDERS.values():
        state = None
        if p.key_field:
            usable = getattr(settings, p.key_field) is not None
            state = "SAVED" if p.id in keys else "SERVER" if usable else "MISSING"
            if p.id in keys and (not usable or base.key_encryption_secret is None):
                state = "UNREADABLE"
        providers.append(
            ProviderOut(
                id=p.id,
                title=p.title,
                about=p.about,
                local=p.local,
                needs_key=p.needs_key,
                key=state,
                key_saved_at=keys[p.id].created_at if p.id in keys else None,
                key_page=p.key_page,
                price_page=p.price_page,
                default_model=p.default_model,
                default_address=base.local_model_url if p.id == "ollama" else "",
                known_prices=[
                    KnownPrice(model_id=m, input_usd_per_million=i, output_usd_per_million=o)
                    for m, (i, o) in p.prices.items()
                ],
            )
        )
    known = PROVIDERS[settings.model_provider]
    return ModelSettingsOut(
        current=ChosenModel(
            provider=known.id,
            title=known.title,
            model_id=settings.model_id,
            base_url=settings.model_base_url,
            context_tokens=settings.model_context_tokens,
            input_usd_per_million=settings.model_input_usd_per_million,
            output_usd_per_million=settings.model_output_usd_per_million,
            max_run_cost_usd=settings.max_run_cost_usd,
            local=known.local,
            chosen_at=row.created_at if row else None,
        ),
        providers=providers,
        can_save_keys=base.key_encryption_secret is not None,
        live_data=settings.data_mode == "live",
        live_problem=settings.not_ready(),
        search_model=settings.model_id if settings.model_provider == "claude" else settings.search_model_id,
    )
