"""Score one opportunity again with other scoring settings. No model is asked: the facts stay, the arithmetic is new.

What can change without new research is worked out again: how old the event is, and which sources may still be used."""

import hashlib
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.auth.access import Actor
from app.models import tables as t
from app.orchestration.store import add_event
from app.services.audit import record
from app.services.locks import lock
from app.services.opportunity import event_urgency, evidence_gate, excluded_by_profile, recency
from app.services.scoring import Factor, calculate

NO_BUDGET = {"maxToolCalls": 0, "maxTokens": 0, "maxCostUsd": 0}


def new_config(session: Session, actor: Actor, config_id: uuid.UUID, weights: dict[str, int]) -> t.ScoringConfig:
    """A draft with other weights. The meaning of each factor and the age limit stay those of the approved version."""
    lock(session, actor.organisation_id, "scoring")
    existing = session.get(t.ScoringConfig, config_id)
    if existing is not None:
        if existing.weights != weights:
            raise ApiError(409, "This Idempotency-Key was used for a different request")
        return existing
    base = session.scalars(
        select(t.ScoringConfig)
        .where(t.ScoringConfig.status == "APPROVED")
        .order_by(t.ScoringConfig.version_no.desc())
        .limit(1)
    ).first()
    if base is None:
        raise ApiError(409, "Approved scoring settings are needed first")
    row = t.ScoringConfig(
        id=config_id,
        organisation_id=actor.organisation_id,
        version_no=(session.scalar(select(func.max(t.ScoringConfig.version_no))) or 0) + 1,
        weights=weights,
        anchors=base.anchors,
        recency=base.recency,
        status="DRAFT",
    )
    session.add(row)
    session.flush()
    record(session, actor, "DRAFT_SCORING", "scoring_config", row.id, {"weights": weights})
    return row


def approve_config(session: Session, actor: Actor, config_id: uuid.UUID, version: int, reason: str) -> t.ScoringConfig:
    row = session.scalars(select(t.ScoringConfig).where(t.ScoringConfig.id == config_id).with_for_update()).first()
    if row is None:
        raise ApiError(404, "The scoring settings were not found")
    if row.version_no != version or row.status == "SUPERSEDED":
        raise ApiError(409, "The scoring settings have changed. Read them again first", code="STALE_VERSION")
    if row.status == "DRAFT":
        row.status, row.approved_by = "APPROVED", actor.user_id
        record(session, actor, "APPROVE_SCORING", "scoring_config", row.id, {"reason": reason})
        session.flush()
    return row


def rescore(
    session: Session, actor: Actor, key: str, opportunity_id: uuid.UUID, config_id: uuid.UUID
) -> t.AgentExecution:
    """Adds a score and a finished run that names it. The earlier scores stay."""
    key = f"RESCORE:{key}"
    digest = hashlib.sha256(f"{opportunity_id}|{config_id}".encode()).hexdigest()
    lock(session, actor.organisation_id, f"run:{key}")
    earlier = session.scalars(select(t.AgentExecution).where(t.AgentExecution.idempotency_key == key)).first()
    if earlier is not None:
        if earlier.request_hash != digest:
            raise ApiError(409, "This Idempotency-Key was used for a different request")
        return earlier
    found = session.scalars(select(t.Opportunity).where(t.Opportunity.id == opportunity_id).with_for_update()).first()
    config = session.get(t.ScoringConfig, config_id)
    if found is None or found.current_score_id is None or config is None:
        raise ApiError(404, "The opportunity or the scoring settings were not found")
    if config.status != "APPROVED":
        raise ApiError(409, "The scoring settings must be approved first")
    old = session.get_one(t.OpportunityScore, found.current_score_id)
    first = research_run(session, old.execution_id)
    now = datetime.now(UTC)
    as_of = datetime.fromisoformat(first.snapshot["asOf"]) if first.mode == "FIXTURE" else now
    run = t.AgentExecution(
        organisation_id=actor.organisation_id,
        parent_execution_id=first.id,
        requested_by=actor.user_id,
        idempotency_key=key,
        request_hash=digest,
        status="COMPLETED",
        mode=first.mode,
        agent_mode=first.agent_mode,
        budget=NO_BUDGET,
        snapshot={
            "kind": "RESCORE",
            "input": {"opportunityId": str(opportunity_id), "scoringConfigId": str(config_id)},
            "capabilityVersionId": first.snapshot["capabilityVersionId"],
            "asOf": as_of.isoformat(),
            "modelId": "",
        },
        started_at=now,
        finished_at=now,
    )
    session.add(run)
    session.flush()
    score = _score(session, found, old, first, run, config, as_of.date())
    session.add(score)
    session.flush()
    found.current_score_id, found.version = score.id, found.version + 1
    add_event(session, run, "RUN_FINISHED", "COMPLETED", "The opportunity was scored again")
    details = {"scoringConfigId": str(config_id), "from": float(old.score), "to": float(score.score)}
    record(session, actor, "RESCORE_OPPORTUNITY", "opportunity", found.id, details)
    return run


def research_run(session: Session, execution_id: uuid.UUID) -> t.AgentExecution:
    """The run whose agents found the facts. A new score points to it, however often it was made again."""
    run = session.get_one(t.AgentExecution, execution_id)
    if run.snapshot.get("kind") == "RESCORE" and run.parent_execution_id is not None:
        return session.get_one(t.AgentExecution, run.parent_execution_id)
    return run


def _score(
    session: Session,
    found: t.Opportunity,
    old: t.OpportunityScore,
    first: t.AgentExecution,
    run: t.AgentExecution,
    config: t.ScoringConfig,
    today: date,
) -> t.OpportunityScore:
    signal = session.get_one(t.BuyingSignal, found.signal_id)
    company = session.get_one(t.Company, found.company_id)
    max_days = config.recency["defaultDays"]
    factors = _usable(session, old.factors["factors"])
    for f in factors:
        if f["factor"] == Factor.URGENCY and f["value"] is not None:
            value, reason = event_urgency(signal, today, max_days)
            f["value"], f["reason"] = min(f["value"], value), reason if value < f["value"] else f["reason"]
    gate = evidence_gate(session, company.id, signal.id, found.service_id, run)
    if recency(signal.event_date, today, max_days) != "CURRENT":
        gate = replace(gate, has_current_verified_signal=False)
    result = calculate(
        {Factor(f["factor"]): f["value"] for f in factors},
        gate,
        excluded=excluded_by_profile(first.snapshot["profile"], company.industry),
        weights={Factor(k): v for k, v in config.weights.items()},
    )
    return t.OpportunityScore(
        organisation_id=found.organisation_id,
        opportunity_id=found.id,
        scoring_config_id=config.id,
        factors=old.factors | {"factors": factors, "weights": config.weights},
        score=result.score,
        coverage=result.coverage,
        gate_passed=result.gate_passed,
        tier=result.tier.value,
        explanation=f"Scored again with scoring settings {config.version_no}. The score was {old.score:.1f} before. "
        "The facts are those of the earlier run.",
        execution_id=run.id,
    )


def _usable(session: Session, factors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A factor whose sources were all withdrawn becomes unknown. It is never guessed."""
    cited = {uuid.UUID(i) for f in factors for i in f["evidenceIds"]}
    allowed = {
        str(i)
        for i in session.scalars(
            select(t.Evidence.id).where(t.Evidence.id.in_(cited), t.Evidence.permission_status == "ALLOWED")
        )
    }
    kept = []
    for f in factors:
        ids = [i for i in f["evidenceIds"] if i in allowed]
        lost = f["value"] is not None and f["evidenceIds"] and not ids
        kept.append(f | {"evidenceIds": ids} | ({"value": None, "reason": "Its source was withdrawn"} if lost else {}))
    return kept
