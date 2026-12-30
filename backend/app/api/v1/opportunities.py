"""Read opportunities with their score and evidence."""

import uuid
from typing import Annotated, Any, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.paging import PageQuery, idempotency_key, page
from app.api.v1.campaigns import RunAccepted
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel
from app.services.audit import record
from app.services.rescoring import rescore, research_run

api = APIBlueprint("opportunities", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Opportunities")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
OLD_PAGE = "This page shows that the role exists. It is old, so the name on it is not shown."
ReviewStatus = Literal["NEW", "REVIEWED", "QUALIFIED", "DISQUALIFIED", "WATCHING", "ARCHIVED"]
Tier = Literal["HOT", "WARM", "COLD", "NOT_QUALIFIED", "NEEDS_RESEARCH"]


class CompanyRef(ApiModel):
    id: uuid.UUID
    name: str
    domain: str


class SignalRef(ApiModel):
    id: uuid.UUID
    type: str
    title: str
    verification_status: str
    event_date: str | None


class ServiceRef(ApiModel):
    id: uuid.UUID
    name: str


class FactorOut(ApiModel):
    factor: str
    value: float | None
    weight: int
    reason: str
    evidence_ids: list[uuid.UUID]


class ScoreOut(ApiModel):
    id: uuid.UUID
    value: float
    tier: Tier
    coverage: float
    evidence_gate_passed: bool
    version: int


class ScoreDetail(ScoreOut):
    factors: list[FactorOut]
    scoring_config_id: uuid.UUID
    scoring_version: int


class EarlierScore(ApiModel):
    id: uuid.UUID
    value: float
    tier: Tier
    scoring_version: int
    created_at: AwareDatetime


class Rescore(ApiModel):
    scoring_config_id: uuid.UUID


class EvidenceOut(ApiModel):
    id: uuid.UUID
    title: str
    url: str
    publisher: str | None
    source_type: str
    published_at: AwareDatetime | None
    retrieved_at: AwareDatetime
    excerpt: str
    relation: str


class ContactOut(ApiModel):
    """A name is shown only while its public page is recent. There is never an e-mail address or phone number."""

    name: str | None
    designation: str
    status: str
    source_url: str | None


class VendorOut(ApiModel):
    name: str
    relationship: str
    description: str


class OpportunityOut(ApiModel):
    id: uuid.UUID
    version: int
    company: CompanyRef
    signal: SignalRef
    matched_service: ServiceRef
    score: ScoreOut
    status: str
    mode: str
    needs_recheck: bool


class OpportunityDetail(OpportunityOut):
    score: ScoreDetail
    why_now: str
    explanation: str
    proposed_solution: str
    assumptions: list[str]
    recommended_action: str
    evidence_ids: list[uuid.UUID]
    evidence: list[EvidenceOut]
    contacts: list[ContactOut]
    vendors: list[VendorOut]
    scores: list[EarlierScore]


class OpportunityPage(ApiModel):
    items: list[OpportunityOut]
    next_cursor: str | None
    total: int


class OpportunityQuery(PageQuery):
    campaign_id: uuid.UUID | None = None
    tier: Tier | None = None
    score_min: Annotated[float, Field(ge=0, le=100)] | None = None
    status: ReviewStatus | None = None
    sort: Literal["newest", "score"] = "newest"


class Review(ApiModel):
    status: ReviewStatus
    expected_version: Annotated[int, Field(ge=1)]


class NewFeedback(ApiModel):
    opportunity_id: uuid.UUID
    outcome: Literal["RELEVANT", "NOT_RELEVANT", "WON", "LOST"]
    notes: Annotated[str, Field(max_length=2000)] | None = None
    score_version_id: uuid.UUID


class FeedbackOut(ApiModel):
    id: uuid.UUID
    outcome: str


class OpportunityPath(ApiModel):
    opportunity_id: uuid.UUID


def _rows() -> Any:
    versions = (
        select(func.count())
        .where(t.OpportunityScore.opportunity_id == t.Opportunity.id)
        .correlate(t.Opportunity)
        .scalar_subquery()
    )
    # A source was withdrawn after the score was made, so the score may rest on something we no longer use.
    withdrawn = (
        select(t.OpportunityEvidence.evidence_id)
        .join(t.Evidence, t.Evidence.id == t.OpportunityEvidence.evidence_id)
        .where(t.OpportunityEvidence.opportunity_id == t.Opportunity.id, t.Evidence.permission_status != "ALLOWED")
        .correlate(t.Opportunity)
        .exists()
    )
    return (
        select(
            t.Opportunity,
            t.Company,
            t.BuyingSignal,
            t.Capability,
            t.OpportunityScore,
            t.AgentExecution.mode,
            versions,
            withdrawn,
        )
        .join(t.Company, t.Company.id == t.Opportunity.company_id)
        .join(t.BuyingSignal, t.BuyingSignal.id == t.Opportunity.signal_id)
        .join(t.Capability, t.Capability.id == t.Opportunity.service_id)
        .join(t.OpportunityScore, t.OpportunityScore.id == t.Opportunity.current_score_id)
        .join(t.AgentExecution, t.AgentExecution.id == t.OpportunityScore.execution_id)
    )


def _summary(row: Any) -> dict[str, Any]:
    opportunity, company, signal, service, score, mode, versions, withdrawn = row[:8]
    return {
        "id": opportunity.id,
        "version": opportunity.version,
        "company": CompanyRef(id=company.id, name=company.legal_name, domain=company.canonical_domain),
        "signal": SignalRef(
            id=signal.id,
            type=signal.type,
            title=signal.title,
            verification_status=signal.status,
            event_date=signal.event_date.isoformat() if signal.event_date else None,
        ),
        "matched_service": ServiceRef(id=service.id, name=service.name),
        "score": {
            "id": score.id,
            "value": float(score.score),
            "tier": score.tier,
            "coverage": float(score.coverage),
            "evidence_gate_passed": score.gate_passed,
            "version": versions,
        },
        "status": opportunity.status,
        "mode": mode,
        "needs_recheck": withdrawn,
    }


@api.get("/opportunities", summary="List opportunities", responses={200: OpportunityPage}, security=BEARER)
@require()
def opportunities(query: OpportunityQuery):
    statement = _rows()
    if query.campaign_id:
        statement = statement.join(
            t.OpportunityCampaign, t.OpportunityCampaign.opportunity_id == t.Opportunity.id
        ).where(t.OpportunityCampaign.campaign_id == query.campaign_id)
    if query.tier:
        statement = statement.where(t.OpportunityScore.tier == query.tier)
    if query.score_min is not None:
        statement = statement.where(t.OpportunityScore.score >= query.score_min)
    if query.status:
        statement = statement.where(t.Opportunity.status == query.status)
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        first = t.OpportunityScore.score if query.sort == "score" else t.Opportunity.created_at
        rows, cursor, total = page(session, query, statement, first, t.Opportunity.id)
        items = [OpportunityOut.model_validate(_summary(r)) for r in rows]
    return OpportunityPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


@api.get(
    "/opportunities/<uuid:opportunity_id>",
    summary="One opportunity with its evidence",
    responses={200: OpportunityDetail},
    security=BEARER,
)
@require()
def opportunity(path: OpportunityPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = session.execute(_rows().where(t.Opportunity.id == path.opportunity_id)).first()
        if row is None:
            raise ApiError(404, "The opportunity was not found")
        found, score = row[0], row[4]
        sources = session.execute(
            select(t.Evidence, t.OpportunityEvidence.relation)
            .join(t.OpportunityEvidence, t.OpportunityEvidence.evidence_id == t.Evidence.id)
            .where(t.OpportunityEvidence.opportunity_id == found.id, t.Evidence.permission_status == "ALLOWED")
            .order_by(t.Evidence.published_at.desc().nulls_last(), t.Evidence.id)
        ).all()
        # A page that is too old to show a name may not show it through its text either.
        old_pages = set(
            session.scalars(
                select(t.Contact.evidence_id).where(
                    t.Contact.company_id == found.company_id, t.Contact.status == "ROLE_ONLY"
                )
            )
        )
        summary = _summary(row)
        weights = score.factors["weights"]
        factors = [FactorOut(weight=weights[f["factor"]], **_snake(f)) for f in score.factors["factors"]]
        detail = OpportunityDetail(
            **summary
            | {
                "score": ScoreDetail(
                    factors=factors,
                    scoring_config_id=score.scoring_config_id,
                    scoring_version=session.get_one(t.ScoringConfig, score.scoring_config_id).version_no,
                    **summary["score"],
                )
            },
            why_now=found.rationale,
            explanation=score.explanation,
            proposed_solution=score.factors["proposedSolution"],
            assumptions=found.assumptions,
            recommended_action=score.factors["recommendedAction"],
            evidence_ids=[e.id for e, _relation in sources],
            evidence=[
                EvidenceOut(
                    id=e.id,
                    title=e.title,
                    url=e.canonical_uri,
                    publisher=e.publisher,
                    source_type=e.source_type,
                    published_at=e.published_at,
                    retrieved_at=e.retrieved_at,
                    excerpt=OLD_PAGE if e.id in old_pages else e.excerpt,
                    relation=relation,
                )
                for e, relation in sources
            ],
            contacts=_contacts(session, found.company_id),
            vendors=_vendors(session, research_run(session, score.execution_id).id, found),
            scores=_scores(session, found.id),
        )
    return detail.model_dump(mode="json", by_alias=True)


@api.patch(
    "/opportunities/<uuid:opportunity_id>",
    summary="Record the review of an opportunity",
    responses={200: OpportunityOut},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def review(path: OpportunityPath, body: Review):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = session.scalars(
            select(t.Opportunity).where(t.Opportunity.id == path.opportunity_id).with_for_update()
        ).first()
        if row is None:
            raise ApiError(404, "The opportunity was not found")
        if row.version != body.expected_version:
            raise ApiError(409, "Someone else changed this opportunity. Reload it first", code="STALE_VERSION")
        if row.status != body.status:
            record(
                session,
                g.actor,
                "REVIEW_OPPORTUNITY",
                "opportunity",
                row.id,
                {"from": row.status, "to": body.status},
            )
            row.status, row.version = body.status, row.version + 1
            session.flush()
        found = session.execute(_rows().where(t.Opportunity.id == row.id)).one()
        return OpportunityOut.model_validate(_summary(found)).model_dump(mode="json", by_alias=True)


@api.post(
    "/opportunities/<uuid:opportunity_id>/rescore",
    summary="Score an opportunity again with other scoring settings",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def score_again(path: OpportunityPath, body: Rescore):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        run = rescore(session, g.actor, idempotency_key(), path.opportunity_id, body.scoring_config_id)
        url = f"/api/v1/executions/{run.id}"
        reply = RunAccepted(execution_id=run.id, status=run.status, status_url=url, stream_url=f"{url}/stream")
    return reply.model_dump(mode="json", by_alias=True), 202


@api.post("/feedback", summary="Say how an opportunity turned out", responses={201: FeedbackOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def feedback(body: NewFeedback):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        score = session.get(t.OpportunityScore, body.score_version_id)
        if score is None or score.opportunity_id != body.opportunity_id:
            raise ApiError(404, "The opportunity or its score was not found")
        row = t.Feedback(organisation_id=g.actor.organisation_id, user_id=g.actor.user_id, **body.model_dump())
        session.add(row)
        session.flush()
        return FeedbackOut(id=row.id, outcome=row.outcome).model_dump(mode="json", by_alias=True), 201


def _scores(session: Session, opportunity_id: uuid.UUID) -> list[EarlierScore]:
    """Every score, the newest first. A score is never changed or removed."""
    rows = session.execute(
        select(t.OpportunityScore, t.ScoringConfig.version_no)
        .join(t.ScoringConfig, t.ScoringConfig.id == t.OpportunityScore.scoring_config_id)
        .where(t.OpportunityScore.opportunity_id == opportunity_id)
        .order_by(t.OpportunityScore.created_at.desc(), t.OpportunityScore.id)
        .limit(20)
    )
    return [
        EarlierScore(id=s.id, value=float(s.score), tier=s.tier, scoring_version=no, created_at=s.created_at)
        for s, no in rows
    ]


def _contacts(session: Session, company_id: uuid.UUID) -> list[ContactOut]:
    rows = session.execute(
        select(t.Contact, t.Evidence.canonical_uri)
        .outerjoin(t.Evidence, t.Evidence.id == t.Contact.evidence_id)
        .where(t.Contact.company_id == company_id)
        .where(or_(t.Evidence.id.is_(None), t.Evidence.permission_status == "ALLOWED"))
        .order_by(t.Contact.status.desc(), t.Contact.designation, t.Contact.id)
    )
    return [
        ContactOut(name=c.name, designation=c.designation, status=c.status, source_url=url if c.name else None)
        for c, url in rows
    ]


def _vendors(session: Session, run_id: uuid.UUID, found: t.Opportunity) -> list[VendorOut]:
    """What the competitor agent found in the run that made the score. It never changes the score."""
    output = session.scalars(
        select(t.AgentTask.output).where(
            t.AgentTask.execution_id == run_id,
            t.AgentTask.agent_code == "AG-010",
            t.AgentTask.branch_key == f"{found.company_id}:{found.service_id}",
        )
    ).first()
    return [
        VendorOut(name=v["name"], relationship=v["relationship"], description=v["description"])
        for v in (output or {}).get("vendors", [])
    ]


def _snake(factor: dict[str, Any]) -> dict[str, Any]:
    return {
        "factor": factor["factor"],
        "value": factor["value"],
        "reason": factor["reason"],
        "evidence_ids": factor["evidenceIds"],
    }
