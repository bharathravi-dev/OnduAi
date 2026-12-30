"""One campaign in both modes, side by side. It shows counts and costs; people judge which answers are right."""

import uuid
from datetime import UTC, datetime

from pydantic import AwareDatetime
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import tables as t
from app.schemas.contracts import AgentMode, ApiModel


class ModeResult(ApiModel):
    execution_id: uuid.UUID
    agent_mode: AgentMode
    status: str
    started_at: AwareDatetime | None
    seconds: float | None  # from start to end, or until now
    tool_calls: int
    tokens: int
    cost_usd: float
    failed_steps: int
    companies: int
    claims: dict[str, int]  # facts by verification status
    opportunities: int


class ModeScore(ApiModel):
    score: float
    tier: str


class ComparedOpportunity(ApiModel):
    id: uuid.UUID
    company: str
    signal: str
    service: str
    native: ModeScore | None
    bmad: ModeScore | None


class Comparison(ApiModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_name: str
    model_id: str
    canned: bool  # canned answers are the same in both modes, so they prove nothing about accuracy
    results: list[ModeResult]
    opportunities: list[ComparedOpportunity]


def compare(session: Session, comparison_id: uuid.UUID) -> Comparison | None:
    found = session.scalars(select(t.AgentExecution).where(t.AgentExecution.comparison_id == comparison_id)).all()
    if not found:
        return None
    runs = sorted(found, key=lambda run: run.agent_mode != "NATIVE")
    campaign = session.get_one(t.Campaign, runs[0].campaign_id)
    scores = {run.agent_mode: _scores(session, run.id) for run in runs}
    native, bmad = scores.get("NATIVE", {}), scores.get("BMAD", {})
    rows = session.execute(
        select(t.Opportunity.id, t.Company.legal_name, t.BuyingSignal.title, t.Capability.name)
        .join(t.Company, t.Company.id == t.Opportunity.company_id)
        .join(t.BuyingSignal, t.BuyingSignal.id == t.Opportunity.signal_id)
        .join(t.Capability, t.Capability.id == t.Opportunity.service_id)
        .where(t.Opportunity.id.in_(set(native) | set(bmad)))
        .order_by(t.Company.legal_name, t.BuyingSignal.title, t.Opportunity.id)
    ).all()
    model = runs[0].snapshot["modelId"]
    return Comparison(
        id=comparison_id,
        campaign_id=campaign.id,
        campaign_name=campaign.name,
        model_id=model,
        canned=model == "fixture",
        results=[_result(session, run, len(scores[run.agent_mode])) for run in runs],
        opportunities=[
            ComparedOpportunity(
                id=row_id,
                company=company,
                signal=signal,
                service=service,
                native=native.get(row_id),
                bmad=bmad.get(row_id),
            )
            for row_id, company, signal, service in rows
        ],
    )


def _scores(session: Session, run_id: uuid.UUID) -> dict[uuid.UUID, ModeScore]:
    rows = session.scalars(
        select(t.OpportunityScore)
        .where(t.OpportunityScore.execution_id == run_id)
        .order_by(t.OpportunityScore.created_at)
    )
    return {row.opportunity_id: ModeScore(score=float(row.score), tier=row.tier) for row in rows}


def _result(session: Session, run: t.AgentExecution, opportunities: int) -> ModeResult:
    claims = session.execute(
        select(t.Claim.verification_status, func.count())
        .where(t.Claim.execution_id == run.id, t.Claim.claim_kind == "FACT")
        .group_by(t.Claim.verification_status)
    ).all()
    tasks = session.execute(
        select(t.AgentTask.agent_code, t.AgentTask.status).where(t.AgentTask.execution_id == run.id)
    )
    steps = [(agent, status) for agent, status in tasks]
    ended = run.finished_at or datetime.now(UTC)
    return ModeResult(
        execution_id=run.id,
        agent_mode=AgentMode(run.agent_mode),
        status=run.status,
        started_at=run.started_at,
        seconds=(ended - run.started_at).total_seconds() if run.started_at else None,
        tool_calls=run.tool_calls_used,
        tokens=run.tokens_used,
        cost_usd=float(run.cost_used_usd),
        failed_steps=sum(status in ("FAILED", "BLOCKED") for _agent, status in steps),
        companies=sum(agent == "AG-005" for agent, _status in steps),
        claims={status: count for status, count in claims},
        opportunities=opportunities,
    )
