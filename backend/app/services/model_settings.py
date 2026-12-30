"""Which model an organisation uses. An admin's choice in the app comes before the server's environment."""

import uuid
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import vault
from app.api.errors import ApiError
from app.auth.access import Actor
from app.config import Settings
from app.models.tables import ModelSetting, ProviderKey
from app.providers.catalog import PROVIDERS
from app.providers.wire import address_problem
from app.services.audit import record
from app.services.locks import lock


def latest(session: Session) -> ModelSetting | None:
    return session.scalars(select(ModelSetting).order_by(ModelSetting.version_no.desc()).limit(1)).first()


def saved_keys(session: Session) -> dict[str, ProviderKey]:
    return {k.provider: k for k in session.scalars(select(ProviderKey))}


def with_keys(session: Session, settings: Settings) -> Settings:
    """The server's settings with this organisation's own keys in place of the server's."""
    if settings.key_encryption_secret is None:
        return settings
    keys = {}
    for row in saved_keys(session).values():
        field = PROVIDERS[row.provider].key_field
        key = vault.open_key(settings.key_encryption_secret, row.organisation_id, row.provider, row.locked_key)
        if field and key:
            keys[field] = key
    return settings.model_copy(update=keys)


def values(row: ModelSetting) -> dict[str, object]:
    return {
        "model_settings_id": str(row.id),
        "model_provider": row.provider,
        "model_id": row.model_id,
        "model_base_url": row.base_url,
        "model_context_tokens": row.context_tokens,
        "model_input_usd_per_million": float(row.input_usd_per_million),
        "model_output_usd_per_million": float(row.output_usd_per_million),
        "max_run_cost_usd": float(row.max_run_cost_usd),
    }


def effective(session: Session, settings: Settings) -> Settings:
    """For a new run: the newest choice of this organisation."""
    row = latest(session)
    return with_keys(session, settings).model_copy(update=values(row) if row else {})


def for_run(session: Session, settings: Settings, model_settings_id: str | None) -> Settings:
    """For a run that was already requested: the choice it was requested with, and the keys of today."""
    row = session.get(ModelSetting, uuid.UUID(model_settings_id)) if model_settings_id else None
    return with_keys(session, settings).model_copy(update=values(row) if row else {})


def refuse_unready(settings: Settings) -> None:
    if problem := settings.not_ready():
        raise ApiError(409, problem, code="MODEL_NOT_READY")


def save_key(session: Session, actor: Actor, settings: Settings, provider: str, key: str) -> None:
    if settings.key_encryption_secret is None:
        raise ApiError(409, "Keys cannot be saved yet. Run `make setup` on the server, then start OnduAI again")
    lock(session, actor.organisation_id, "provider-keys")
    session.execute(delete(ProviderKey).where(ProviderKey.provider == provider))
    row = ProviderKey(
        organisation_id=actor.organisation_id,
        created_by=actor.user_id,
        provider=provider,
        locked_key=vault.lock_key(settings.key_encryption_secret, actor.organisation_id, provider, key),
    )
    session.add(row)
    session.flush()
    record(session, actor, "SAVE_PROVIDER_KEY", "provider_key", row.id, {"provider": provider})


def remove_key(session: Session, actor: Actor, provider: str) -> None:
    lock(session, actor.organisation_id, "provider-keys")
    row = saved_keys(session).get(provider)
    if row is None:
        raise ApiError(404, "No key is saved for this provider")
    session.delete(row)
    record(session, actor, "REMOVE_PROVIDER_KEY", "provider_key", row.id, {"provider": provider})


def proposed(
    session: Session,
    settings: Settings,
    provider: str,
    model_id: str,
    base_url: str = "",
    context_tokens: int | None = None,
    prices: tuple[float, float] = (0, 0),
    max_run_cost_usd: float = 0,
) -> Settings:
    """The settings as they would be with this choice. Nothing is saved."""
    known = PROVIDERS[provider]
    if base_url and not known.local:
        raise ApiError(422, f"{known.title} has a fixed address")
    if provider == "local-server" and not base_url:
        raise ApiError(422, "Give the address of the local model server")
    if base_url and (problem := address_problem(base_url, settings)):
        raise ApiError(422, problem)
    return with_keys(session, settings).model_copy(
        update={
            "model_settings_id": None,
            "model_provider": provider,
            "model_id": "fixture" if provider == "fixture" else model_id,
            "model_base_url": base_url,
            "model_context_tokens": context_tokens or settings.model_context_tokens,
            "model_input_usd_per_million": prices[0],
            "model_output_usd_per_million": prices[1],
            "max_run_cost_usd": max_run_cost_usd,
        }
    )


def check_costs(chosen: Settings) -> None:
    """A paid model never runs without its prices and a limit, because the limit is worked out from the prices."""
    provider = PROVIDERS[chosen.model_provider]
    if chosen.model_provider == "fixture":
        return
    if not chosen.model_id:
        raise ApiError(422, "Choose a model")
    if provider.local:
        if chosen.model_input_usd_per_million or chosen.model_output_usd_per_million:
            raise ApiError(422, "A local model has no price")
        return
    if not (chosen.model_input_usd_per_million and chosen.model_output_usd_per_million):
        raise ApiError(422, "Give both prices of the model, so a run can stop at its limit")
    if chosen.max_run_cost_usd <= 0:
        raise ApiError(422, "Set the most one run may cost")


def choose(session: Session, actor: Actor, chosen: Settings) -> ModelSetting:
    lock(session, actor.organisation_id, "model-settings")
    before = latest(session)
    row = ModelSetting(
        organisation_id=actor.organisation_id,
        created_by=actor.user_id,
        version_no=(before.version_no if before else 0) + 1,
        provider=chosen.model_provider,
        model_id=chosen.model_id,
        base_url=chosen.model_base_url,
        context_tokens=chosen.model_context_tokens,
        input_usd_per_million=Decimal(str(chosen.model_input_usd_per_million)),
        output_usd_per_million=Decimal(str(chosen.model_output_usd_per_million)),
        max_run_cost_usd=Decimal(str(chosen.max_run_cost_usd)),
    )
    session.add(row)
    session.flush()
    details = {
        "provider": row.provider,
        "modelId": row.model_id,
        "maxRunCostUsd": chosen.max_run_cost_usd,
        "before": f"{before.provider}, {before.model_id}, {before.max_run_cost_usd} USD" if before else None,
    }
    record(session, actor, "CHOOSE_MODEL", "model_setting", row.id, details)
    return row
