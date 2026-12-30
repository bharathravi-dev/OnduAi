"""Outreach drafts, their approval and export. OnduAI never sends anything."""

import uuid
from typing import Annotated, Any, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import policy
from app.api.errors import ApiError
from app.api.paging import idempotency_key
from app.api.v1.assist import accepted
from app.api.v1.campaigns import RunAccepted
from app.api.v1.opportunities import OpportunityPath
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel
from app.services import conversations, drafts
from app.services.assist import request_assist
from app.services.audit import record

api = APIBlueprint("outreach", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Outreach drafts")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
Channel = Literal["EMAIL_DRAFT", "PROFESSIONAL_MESSAGE_DRAFT"]
Purpose = Literal["FIRST_MESSAGE", "FOLLOW_UP", "MEETING_REQUEST"]


class NewDraft(ApiModel):
    channel: Channel = "EMAIL_DRAFT"
    recipient_role: Annotated[str, Field(min_length=1, max_length=200)]
    tone: Literal["FORMAL", "CONCISE", "CONSULTATIVE"] = "CONSULTATIVE"
    purpose: Purpose = "FIRST_MESSAGE"


class DraftPath(ApiModel):
    draft_id: uuid.UUID


class ApprovalPath(ApiModel):
    approval_id: uuid.UUID


class CompanyPath(ApiModel):
    company_id: uuid.UUID


class DraftEdit(ApiModel):
    subject: Annotated[str, Field(max_length=200)] | None
    body: Annotated[str, Field(min_length=1, max_length=drafts.MAX_BODY)]
    expected_revision: Annotated[int, Field(ge=1)]


class Exact(ApiModel):
    revision_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ApprovalDecision(Exact):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class NoContact(ApiModel):
    active: bool
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class RuleResult(ApiModel):
    rule: str
    passed: bool
    detail: str


class DraftSource(ApiModel):
    id: uuid.UUID
    title: str
    url: str
    excerpt: str


class ApprovalOut(ApiModel):
    id: uuid.UUID
    status: str
    revision_hash: str
    expires_at: AwareDatetime
    decided_at: AwareDatetime | None
    used_at: AwareDatetime | None
    reason: str | None


class DraftOut(ApiModel):
    id: uuid.UUID
    opportunity_id: uuid.UUID
    company_name: str
    channel: Channel
    purpose: Purpose
    subject: str | None
    body: str
    revision: int
    revision_hash: str
    status: str
    newest_id: uuid.UUID
    created_at: AwareDatetime
    evidence: list[DraftSource]
    checks: list[RuleResult]
    approval: ApprovalOut | None


class DraftItem(ApiModel):
    id: uuid.UUID
    channel: Channel
    purpose: Purpose
    revision: int
    status: str
    created_at: AwareDatetime


class DraftList(ApiModel):
    items: list[DraftItem]


class WaitingItem(ApiModel):
    draft_id: uuid.UUID
    company_name: str
    channel: Channel
    purpose: Purpose
    revision: int
    expires_at: AwareDatetime


class WaitingList(ApiModel):
    items: list[WaitingItem]


class Exported(ApiModel):
    subject: str | None
    body: str


def _session() -> Any:
    return tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id)


def _approval(row: t.Approval) -> ApprovalOut:
    return ApprovalOut(
        id=row.id,
        status=row.status,
        revision_hash=row.revision_hash,
        expires_at=row.expires_at,
        decided_at=row.decided_at,
        used_at=row.executed_at,
        reason=row.reason,
    )


def _company_name(session: Session, opportunity_id: uuid.UUID) -> str:
    return session.scalars(
        select(t.Company.legal_name)
        .join(t.Opportunity, t.Opportunity.company_id == t.Company.id)
        .where(t.Opportunity.id == opportunity_id)
    ).one()


def _draft(session: Session, row: t.OutreachDraft) -> DraftOut:
    newest = session.scalars(
        select(t.OutreachDraft.id)
        .where(t.OutreachDraft.opportunity_id == row.opportunity_id, t.OutreachDraft.channel == row.channel)
        .order_by(t.OutreachDraft.revision_no.desc())
        .limit(1)
    ).one()
    sources = session.scalars(
        select(t.Evidence)
        .join(t.DraftEvidence, t.DraftEvidence.evidence_id == t.Evidence.id)
        .where(t.DraftEvidence.draft_id == row.id, t.Evidence.permission_status == "ALLOWED")
        .order_by(t.Evidence.id)
    )
    approval = drafts.latest_approval(session, row.id)
    return DraftOut(
        id=row.id,
        opportunity_id=row.opportunity_id,
        company_name=_company_name(session, row.opportunity_id),
        channel=row.channel,
        purpose=row.purpose,
        subject=row.subject,
        body=row.body,
        revision=row.revision_no,
        revision_hash=row.revision_hash,
        status=row.status,
        newest_id=newest,
        created_at=row.created_at,
        evidence=[DraftSource(id=e.id, title=e.title, url=e.canonical_uri, excerpt=e.excerpt) for e in sources],
        checks=[RuleResult(rule=f.rule, passed=f.passed, detail=f.detail) for f in policy.review_draft(session, row)],
        approval=_approval(approval) if approval else None,
    )


@api.post(
    "/opportunities/<uuid:opportunity_id>/outreach",
    summary="Draft a message: the first one, a follow-up or a request to meet",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def draft_outreach(path: OpportunityPath, body: NewDraft):
    with _session() as session:
        found = session.get(t.Opportunity, path.opportunity_id)
        if found is None:
            raise ApiError(404, "The opportunity was not found")
        score = session.get_one(t.OpportunityScore, found.current_score_id)
        if not score.gate_passed:
            raise ApiError(409, "The evidence for this opportunity is not good enough to write to the company")
        blocked = select(t.SuppressionEntry.id).where(
            t.SuppressionEntry.company_id == found.company_id, t.SuppressionEntry.active
        )
        if session.scalars(blocked).first():
            raise ApiError(409, "This company must not be contacted", code="POLICY_DENIED")
        history = conversations.history(session, found.id, body.purpose)
        request = {"opportunityId": str(found.id), **body.model_dump(mode="json", by_alias=True, exclude={"purpose"})}
        settings = current_app.extensions["onduai"].settings
        run = request_assist(
            session,
            g.actor,
            settings,
            idempotency_key(),
            "DRAFT_OUTREACH",
            request,
            purpose=body.purpose,
            conversation=history,
        )
        return accepted(run)


@api.get(
    "/opportunities/<uuid:opportunity_id>/drafts",
    summary="Drafts of an opportunity",
    responses={200: DraftList},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def opportunity_drafts(path: OpportunityPath):
    with _session() as session:
        rows = session.scalars(
            select(t.OutreachDraft)
            .where(t.OutreachDraft.opportunity_id == path.opportunity_id, t.OutreachDraft.status != "EXPIRED")
            .order_by(t.OutreachDraft.created_at.desc())
        )
        items = [
            DraftItem(
                id=r.id,
                channel=r.channel,
                purpose=r.purpose,
                revision=r.revision_no,
                status=r.status,
                created_at=r.created_at,
            )
            for r in rows
        ]
    return DraftList(items=items).model_dump(mode="json", by_alias=True)


@api.get("/outreach-drafts/<uuid:draft_id>", summary="One draft", responses={200: DraftOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def draft(path: DraftPath):
    with _session() as session:
        row = session.get(t.OutreachDraft, path.draft_id)
        if row is None:
            raise ApiError(404, "The draft was not found")
        return _draft(session, row).model_dump(mode="json", by_alias=True)


@api.patch(
    "/outreach-drafts/<uuid:draft_id>",
    summary="Change the text. This makes a new revision",
    responses={200: DraftOut},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def edit_draft(path: DraftPath, body: DraftEdit):
    with _session() as session:
        row = drafts.edit(session, g.actor, path.draft_id, body.expected_revision, body.subject or None, body.body)
        return _draft(session, row).model_dump(mode="json", by_alias=True)


@api.post(
    "/outreach-drafts/<uuid:draft_id>/request-approval",
    summary="Ask an admin to approve this exact text",
    responses={201: ApprovalOut},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def request_approval(path: DraftPath, body: Exact):
    with _session() as session:
        approval, new = drafts.ask_approval(session, g.actor, path.draft_id, body.revision_hash)
        if new:  # advice for the person who decides
            row = session.get_one(t.OutreachDraft, path.draft_id)
            sources = session.scalars(
                select(t.Evidence.canonical_uri)
                .join(t.DraftEvidence, t.DraftEvidence.evidence_id == t.Evidence.id)
                .where(t.DraftEvidence.draft_id == row.id)
                .order_by(t.Evidence.id)
            ).all()
            request = {
                "action": "EXPORT_DRAFT",
                "resourceId": str(row.id),
                "policyVersionId": str(policy.VERSION_ID),
                "sourceUrls": list(sources),
                "approvalId": str(approval.id),
                "dataCategories": ["Company news", "Our services"],
            }
            request_assist(
                session,
                g.actor,
                current_app.extensions["onduai"].settings,
                str(approval.id),
                "REVIEW_DRAFT",
                request,
                findings=policy.as_records(policy.review_draft(session, row)),
                draft={"subject": row.subject, "body": row.body},
            )
        return _approval(approval).model_dump(mode="json", by_alias=True), 201


@api.get("/approvals", summary="Drafts that wait for a decision", responses={200: WaitingList}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def waiting():
    with _session() as session:
        rows = session.execute(
            select(t.Approval, t.OutreachDraft)
            .join(t.OutreachDraft, t.OutreachDraft.id == t.Approval.target_id)
            .where(t.Approval.status == "PENDING")
            .order_by(t.Approval.created_at)
            .limit(100)
        ).all()
        items = [
            WaitingItem(
                draft_id=d.id,
                company_name=_company_name(session, d.opportunity_id),
                channel=d.channel,
                purpose=d.purpose,
                revision=d.revision_no,
                expires_at=a.expires_at,
            )
            for a, d in rows
        ]
    return WaitingList(items=items).model_dump(mode="json", by_alias=True)


@api.post(
    "/approvals/<uuid:approval_id>/approve", summary="Approve a draft", responses={200: ApprovalOut}, security=BEARER
)
@require(Role.ADMIN)
def approve(path: ApprovalPath, body: ApprovalDecision):
    with _session() as session:
        row = drafts.decide(session, g.actor, path.approval_id, body.revision_hash, True, body.reason)
        return _approval(row).model_dump(mode="json", by_alias=True)


@api.post(
    "/approvals/<uuid:approval_id>/reject", summary="Reject a draft", responses={200: ApprovalOut}, security=BEARER
)
@require(Role.ADMIN)
def reject(path: ApprovalPath, body: ApprovalDecision):
    with _session() as session:
        row = drafts.decide(session, g.actor, path.approval_id, body.revision_hash, False, body.reason)
        return _approval(row).model_dump(mode="json", by_alias=True)


@api.post(
    "/outreach-drafts/<uuid:draft_id>/export",
    summary="Take out the approved text, once. Nothing is sent",
    responses={200: Exported},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def export(path: DraftPath, body: Exact):
    with _session() as session:
        row = drafts.export(session, g.actor, path.draft_id, body.revision_hash)
        return Exported(subject=row.subject, body=row.body).model_dump(mode="json", by_alias=True)


@api.put("/companies/<uuid:company_id>/no-contact", summary="Mark a company as not to be contacted", security=BEARER)
@require(Role.ADMIN, Role.SALES)
def no_contact(path: CompanyPath, body: NoContact):
    with _session() as session:
        company = session.scalars(select(t.Company).where(t.Company.id == path.company_id).with_for_update()).first()
        if company is None:
            raise ApiError(404, "The company was not found")
        entry = session.scalars(select(t.SuppressionEntry).where(t.SuppressionEntry.company_id == company.id)).first()
        if entry is None:
            entry = t.SuppressionEntry(organisation_id=g.actor.organisation_id, company_id=company.id)
            session.add(entry)
        entry.active, entry.reason = body.active, body.reason
        action = "BLOCK_CONTACT" if body.active else "ALLOW_CONTACT"
        record(session, g.actor, action, "company", company.id, {"reason": body.reason})
    return "", 204
