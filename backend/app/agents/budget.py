"""The model budget of a run. Agents and the web search pay from the same one."""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Engine, update

from app.config import Settings
from app.db import tenant_session
from app.models.tables import AgentExecution


@dataclass(frozen=True)
class Held:
    tokens: int
    cost: Decimal


def price(settings: Settings, tokens_in: int, tokens_out: int) -> Decimal:
    price_in = Decimal(str(settings.model_input_usd_per_million))
    price_out = Decimal(str(settings.model_output_usd_per_million))
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


def hold(
    engine: Engine, organisation_id: uuid.UUID, execution_id: uuid.UUID, held: Held, max_tokens: int, max_cost: float
) -> bool:
    """Hold the most a call could use before making it, so parallel calls cannot overspend together."""
    with tenant_session(engine, organisation_id) as session:
        row = session.execute(
            update(AgentExecution)
            .where(
                AgentExecution.id == execution_id,
                AgentExecution.tokens_used + held.tokens <= max_tokens,
                AgentExecution.cost_used_usd + held.cost <= Decimal(str(max_cost)),
            )
            .values(
                tokens_used=AgentExecution.tokens_used + held.tokens,
                cost_used_usd=AgentExecution.cost_used_usd + held.cost,
            )
            .returning(AgentExecution.id)
        ).first()
    return row is not None


def settle(engine: Engine, organisation_id: uuid.UUID, execution_id: uuid.UUID, held: Held, used: Held) -> None:
    """Replace what was held by what was really used."""
    if not held.tokens:
        return
    with tenant_session(engine, organisation_id) as session:
        session.execute(
            update(AgentExecution)
            .where(AgentExecution.id == execution_id)
            .values(
                tokens_used=AgentExecution.tokens_used - held.tokens + used.tokens,
                cost_used_usd=AgentExecution.cost_used_usd - held.cost + used.cost,
            )
        )
