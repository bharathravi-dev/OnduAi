"""Leads, companies, signals and the overview figures."""

import uuid
from datetime import date
from typing import Any, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.paging import PageQuery, page
from app.auth.access import require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel

api = APIBlueprint("leads", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Leads")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
LeadStatus = Literal["NEW", "QUALIFIED", "DISQUALIFIED", "NEEDS_RESEARCH"]
SignalStatus = Literal["PENDING", "VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONTRADICTED", "STALE"]
# The first state found explains why a company has no opportunity.
WHY_NOT = {
    "CONTRADICTED": "The event it was found for is contradicted by another source",
    "STALE": "The event it was found for is too old",
    "UNVERIFIED": "The event it was found for could not be confirmed",
    "PARTIALLY_VERIFIED": "The event it was found for has no confirmed date",
}


class LeadOut(ApiModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_name: str
    company_id: uuid.UUID
    company_name: str
    domain: str
    industry: str | None
    geography: str | None
    identity_status: str
    status: LeadStatus
    discovery_reason: str
    status_reason: str
    created_at: AwareDatetime


class LeadPage(ApiModel):
    items: list[LeadOut]
    next_cursor: str | None
    total: int


class LeadQuery(PageQuery):
    campaign_id: uuid.UUID | None = None
    industry: str | None = Field(None, max_length=100)
    status: LeadStatus | None = None
    search: str | None = Field(None, max_length=100)


class SourceOut(ApiModel):
    id: uuid.UUID
    title: str
    url: str
    publisher: str | None
    published_at: AwareDatetime | None
    excerpt: str
    relation: Literal["SUPPORTS", "CONTRADICTS"]


class ClaimOut(ApiModel):
    id: uuid.UUID
    text: str
    kind: Literal["FACT", "HYPOTHESIS"]
    verification_status: str
    sources: list[SourceOut]


class SignalOut(ApiModel):
    id: uuid.UUID
    company_id: uuid.UUID
    company_name: str
    type: str
    title: str
    description: str
    event_date: str | None
    verification_status: SignalStatus
    strength: float | None
    created_at: AwareDatetime


class SignalPage(ApiModel):
    items: list[SignalOut]
    next_cursor: str | None
    total: int


class SignalQuery(PageQuery):
    company_id: uuid.UUID | None = None
    type: str | None = Field(None, max_length=40)
    verification_status: SignalStatus | None = None
    date_from: date | None = None
    date_to: date | None = None


class CompanyDetail(ApiModel):
    id: uuid.UUID
    name: str
    domain: str
    industry: str | None
    geography: str | None
    identity_status: str
    may_contact: bool
    signals: list[SignalOut]
    claims: list[ClaimOut]


class CompanyPath(ApiModel):
    company_id: uuid.UUID


class AnalyticsQuery(ApiModel):
    """`from` and `to` are days in UTC, both included. They count what was saved in that time."""

    campaign_id: uuid.UUID | None = None
    from_: date | None = Field(None, alias="from")
    to: date | None = None


class Analytics(ApiModel):
    campaigns: int
    leads: dict[str, int]
    signals: dict[str, int]
    opportunities: dict[str, int]
    conversations: dict[str, int]
    meetings_booked: int  # every opportunity that ever had a meeting booked


@api.get("/leads", summary="List leads", responses={200: LeadPage}, security=BEARER)
@require()
def leads(query: LeadQuery):
    statement = (
        select(t.Lead, t.Company, t.Campaign.name)
        .join(t.Company, t.Company.id == t.Lead.company_id)
        .join(t.Campaign, t.Campaign.id == t.Lead.campaign_id)
    )
    if query.campaign_id:
        statement = statement.where(t.Lead.campaign_id == query.campaign_id)
    if query.industry:
        statement = statement.where(func.lower(t.Company.industry) == query.industry.lower())
    if query.status:
        statement = statement.where(t.Lead.status == query.status)
    if query.search:
        statement = statement.where(
            or_(
                t.Company.legal_name.icontains(query.search, autoescape=True),
                t.Company.canonical_domain.icontains(query.search, autoescape=True),
            )
        )
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        rows, cursor, total = page(session, query, statement, t.Lead.created_at, t.Lead.id)
        states: dict[uuid.UUID, set[str]] = {}
        for company_id, status in session.execute(
            select(t.BuyingSignal.company_id, t.BuyingSignal.status).where(
                t.BuyingSignal.company_id.in_([r[1].id for r in rows])
            )
        ):
            states.setdefault(company_id, set()).add(status)
        items = [
            LeadOut(
                id=lead.id,
                campaign_id=lead.campaign_id,
                campaign_name=name,
                company_id=company.id,
                company_name=company.legal_name,
                domain=company.canonical_domain,
                industry=company.industry,
                geography=company.geography,
                identity_status=company.identity_status,
                status=lead.status,
                discovery_reason=lead.discovery_reason,
                status_reason=_reason(lead.status, states.get(company.id, set())),
                created_at=lead.created_at,
            )
            for lead, company, name, *_page in rows
        ]
    return LeadPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


def _reason(status: str, signals: set[str]) -> str:
    if status == "NEW":
        return "Not checked yet"
    if status == "QUALIFIED":
        return "A current event is confirmed and fits a service"
    if status == "DISQUALIFIED":
        return "The customer profile excludes it"
    if "VERIFIED" in signals:
        return "A confirmed event was found, but it did not lead to a scored opportunity"
    return next((text for state, text in WHY_NOT.items() if state in signals), "No dated event was found")


@api.get("/signals", summary="List buying signals", responses={200: SignalPage}, security=BEARER)
@require()
def signals(query: SignalQuery):
    statement = select(t.BuyingSignal, t.Company.legal_name).join(t.Company, t.Company.id == t.BuyingSignal.company_id)
    if query.company_id:
        statement = statement.where(t.BuyingSignal.company_id == query.company_id)
    if query.type:
        statement = statement.where(t.BuyingSignal.type == query.type)
    if query.verification_status:
        statement = statement.where(t.BuyingSignal.status == query.verification_status)
    if query.date_from:
        statement = statement.where(t.BuyingSignal.event_date >= query.date_from)
    if query.date_to:
        statement = statement.where(t.BuyingSignal.event_date <= query.date_to)
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        rows, cursor, total = page(session, query, statement, t.BuyingSignal.created_at, t.BuyingSignal.id)
        items = [_signal(signal, name) for signal, name, *_page in rows]
    return SignalPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


def _signal(signal: t.BuyingSignal, company: str) -> SignalOut:
    return SignalOut(
        id=signal.id,
        company_id=signal.company_id,
        company_name=company,
        type=signal.type,
        title=signal.title,
        description=signal.description,
        event_date=signal.event_date.isoformat() if signal.event_date else None,
        verification_status=signal.status,
        strength=float(signal.strength) if signal.strength is not None else None,
        created_at=signal.created_at,
    )


@api.get(
    "/companies/<uuid:company_id>",
    summary="A company with its checked facts",
    responses={200: CompanyDetail},
    security=BEARER,
)
@require()
def company(path: CompanyPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = session.get(t.Company, path.company_id)
        if row is None:
            raise ApiError(404, "The company was not found")
        events = session.scalars(
            select(t.BuyingSignal)
            .where(t.BuyingSignal.company_id == row.id)
            .order_by(t.BuyingSignal.event_date.desc().nulls_last(), t.BuyingSignal.id)
        )
        detail = CompanyDetail(
            id=row.id,
            name=row.legal_name,
            domain=row.canonical_domain,
            industry=row.industry,
            geography=row.geography,
            identity_status=row.identity_status,
            may_contact=session.scalars(
                select(t.SuppressionEntry.id).where(t.SuppressionEntry.company_id == row.id, t.SuppressionEntry.active)
            ).first()
            is None,
            signals=[_signal(s, row.legal_name) for s in events],
            claims=_claims(session, row.id),
        )
    return detail.model_dump(mode="json", by_alias=True)


def _claims(session: Session, company_id: uuid.UUID) -> list[ClaimOut]:
    """Claims of the newest run that studied this company. Earlier runs repeat the same facts."""
    latest = session.scalar(
        select(t.AgentExecution.id)
        .join(t.Claim, t.Claim.execution_id == t.AgentExecution.id)
        .where(t.Claim.company_id == company_id)
        .order_by(t.AgentExecution.created_at.desc())
        .limit(1)
    )
    claims = session.scalars(
        select(t.Claim)
        .where(t.Claim.company_id == company_id, t.Claim.execution_id == latest)
        .order_by(t.Claim.claim_kind, t.Claim.id)
    ).all()
    sources: dict[uuid.UUID, list[SourceOut]] = {}
    links = session.execute(
        select(t.ClaimEvidence.claim_id, t.ClaimEvidence.relation, t.Evidence)
        .join(t.Evidence, t.Evidence.id == t.ClaimEvidence.evidence_id)
        .where(t.ClaimEvidence.claim_id.in_([c.id for c in claims]), t.Evidence.permission_status == "ALLOWED")
        .order_by(t.ClaimEvidence.relation.desc(), t.Evidence.id)
    )
    for claim_id, relation, e in links:
        source: dict[str, Any] = {
            "id": e.id,
            "title": e.title,
            "url": e.canonical_uri,
            "publisher": e.publisher,
            "published_at": e.published_at,
            "excerpt": e.excerpt,
            "relation": relation,
        }
        sources.setdefault(claim_id, []).append(SourceOut(**source))
    return [
        ClaimOut(
            id=c.id,
            text=c.text,
            kind=c.claim_kind,
            verification_status=c.verification_status,
            sources=sources.get(c.id, []),
        )
        for c in claims
    ]


def _saved(column: Any, query: AnalyticsQuery) -> list[Any]:
    day = func.date(func.timezone("UTC", column))
    limits = [day >= query.from_ if query.from_ else None, day <= query.to if query.to else None]
    return [limit for limit in limits if limit is not None]


@api.get("/analytics", summary="Counts for the overview", responses={200: Analytics}, security=BEARER)
@require()
def analytics(query: AnalyticsQuery):
    one = query.campaign_id
    lead = select(t.Lead.status, func.count()).group_by(t.Lead.status)
    signal = select(t.BuyingSignal.status, func.count()).group_by(t.BuyingSignal.status)
    found = (
        select(t.OpportunityScore.tier, func.count())
        .join(t.Opportunity, t.Opportunity.current_score_id == t.OpportunityScore.id)
        .group_by(t.OpportunityScore.tier)
    )
    if one:
        lead = lead.where(t.Lead.campaign_id == one)
        companies = select(t.Lead.company_id).where(t.Lead.campaign_id == one)
        signal = signal.where(t.BuyingSignal.company_id.in_(companies))
        own = select(t.OpportunityCampaign.opportunity_id).where(t.OpportunityCampaign.campaign_id == one)
        found = found.where(t.Opportunity.id.in_(own))
    talk = select(t.Conversation.stage, func.count()).group_by(t.Conversation.stage)
    booked = (
        select(func.count(t.ConversationEvent.conversation_id.distinct()))
        .join(t.Conversation, t.Conversation.id == t.ConversationEvent.conversation_id)
        .where(t.ConversationEvent.kind == "MEETING_BOOKED")
    )
    if one:
        talk = talk.where(t.Conversation.opportunity_id.in_(own))
        booked = booked.where(t.Conversation.opportunity_id.in_(own))
    talk = talk.where(*_saved(t.Conversation.created_at, query))
    booked = booked.where(*_saved(t.ConversationEvent.created_at, query))
    lead = lead.where(*_saved(t.Lead.created_at, query))
    signal = signal.where(*_saved(t.BuyingSignal.created_at, query))
    found = found.where(*_saved(t.Opportunity.created_at, query))
    campaigns = select(func.count()).select_from(t.Campaign).where(*_saved(t.Campaign.created_at, query))
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        reply = Analytics(
            campaigns=1 if one else session.scalar(campaigns) or 0,
            leads={k: n for k, n in session.execute(lead)},
            signals={k: n for k, n in session.execute(signal)},
            opportunities={k: n for k, n in session.execute(found)},
            conversations={k: n for k, n in session.execute(talk)},
            meetings_booked=session.scalar(booked) or 0,
        )
    return reply.model_dump(mode="json", by_alias=True)
