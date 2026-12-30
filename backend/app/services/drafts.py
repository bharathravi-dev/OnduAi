"""Outreach drafts. A saved text never changes: an edit adds a revision and ends the approval of the old one."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import policy
from app.api.errors import ApiError
from app.auth.access import Actor
from app.models import tables as t
from app.services.audit import record
from app.services.locks import lock
from app.services.notices import approval_decided, approval_needed

MAX_BODY = 3000
APPROVAL_DAYS = 7
EXPORT = "EXPORT_DRAFT"


def revision_hash(opportunity_id: uuid.UUID, channel: str, revision: int, subject: str | None, body: str) -> str:
    parts = [str(opportunity_id), channel, str(revision), subject or "", body]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def add_revision(
    session: Session,
    organisation_id: uuid.UUID,
    *,
    draft_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    channel: str,
    subject: str | None,
    body: str,
    evidence_ids: list[uuid.UUID],
    purpose: str = "FIRST_MESSAGE",
) -> t.OutreachDraft:
    lock(session, organisation_id, f"draft:{opportunity_id}:{channel}")
    older = (t.OutreachDraft.opportunity_id == opportunity_id, t.OutreachDraft.channel == channel)
    revision = (session.scalar(select(func.max(t.OutreachDraft.revision_no)).where(*older)) or 0) + 1
    replaced = session.scalars(
        update(t.OutreachDraft)
        .where(*older, t.OutreachDraft.status != "EXPIRED")
        .values(status="EXPIRED")
        .returning(t.OutreachDraft.id)
    ).all()
    session.execute(
        update(t.Approval)
        .where(t.Approval.target_id.in_(replaced), t.Approval.status.in_(("PENDING", "APPROVED")))
        .values(status="EXPIRED")
    )
    draft = t.OutreachDraft(
        id=draft_id,
        organisation_id=organisation_id,
        opportunity_id=opportunity_id,
        channel=channel,
        subject=subject,
        body=body,
        revision_no=revision,
        revision_hash=revision_hash(opportunity_id, channel, revision, subject, body),
        status="DRAFT",
        purpose=purpose,
    )
    session.add(draft)
    session.flush()
    for evidence_id in dict.fromkeys(evidence_ids):
        session.add(t.DraftEvidence(organisation_id=organisation_id, draft_id=draft_id, evidence_id=evidence_id))
    session.flush()
    return draft


def edit(
    session: Session, actor: Actor, draft_id: uuid.UUID, expected: int, subject: str | None, body: str
) -> t.OutreachDraft:
    old = locked(session, draft_id)
    if old.revision_no != expected or old.status == "EXPIRED":
        raise ApiError(409, "Someone else changed this draft. Reload it first", code="STALE_VERSION")
    if (old.channel == "EMAIL_DRAFT") != bool(subject):
        raise ApiError(422, "An e-mail draft needs a subject, and a message must not have one")
    if (old.subject, old.body) == (subject, body):
        return old
    sources = session.scalars(select(t.DraftEvidence.evidence_id).where(t.DraftEvidence.draft_id == old.id)).all()
    new = add_revision(
        session,
        actor.organisation_id,
        draft_id=uuid.uuid4(),
        opportunity_id=old.opportunity_id,
        channel=old.channel,
        subject=subject,
        body=body,
        evidence_ids=list(sources),
        purpose=old.purpose,
    )
    record(session, actor, "EDIT_DRAFT", "outreach_draft", new.id, {"from": str(old.id), "revision": new.revision_no})
    return new


def ask_approval(session: Session, actor: Actor, draft_id: uuid.UUID, given_hash: str) -> tuple[t.Approval, bool]:
    """Returns the approval and whether it is new. The checks that need no judgement come first."""
    draft = locked(session, draft_id)
    if draft.revision_hash != given_hash or draft.status == "EXPIRED":
        raise ApiError(409, "The draft has changed. Reload it first", code="STALE_VERSION")
    current = latest_approval(session, draft.id)
    if draft.status == "PENDING_APPROVAL" and current is not None:
        return current, False
    if draft.status == "APPROVED" and current is not None and policy.usable(current, draft.revision_hash) is None:
        return current, False
    if failed := [f for f in policy.review_draft(session, draft) if not f.passed]:
        raise ApiError(409, f"The draft breaks rule {failed[0].rule}: {failed[0].detail}", code="POLICY_DENIED")
    approval = t.Approval(
        organisation_id=actor.organisation_id,
        action_type=EXPORT,
        target_id=draft.id,
        revision_hash=draft.revision_hash,
        requested_by=actor.user_id,
        expires_at=datetime.now(UTC) + timedelta(days=APPROVAL_DAYS),
    )
    session.add(approval)
    draft.status = "PENDING_APPROVAL"
    session.flush()
    approval_needed(session, approval)
    record(session, actor, "REQUEST_APPROVAL", "outreach_draft", draft.id, {"approval": str(approval.id)})
    return approval, True


def decide(
    session: Session, actor: Actor, approval_id: uuid.UUID, given_hash: str, approved: bool, reason: str
) -> t.Approval:
    approval = session.get(t.Approval, approval_id)
    if approval is None:
        raise ApiError(404, "The approval was not found")
    draft = locked(session, approval.target_id)
    session.refresh(approval, with_for_update=True)
    wanted = "APPROVED" if approved else "REJECTED"
    if approval.revision_hash != given_hash or draft.revision_hash != given_hash:
        raise ApiError(409, "The text changed after the approval was asked for", code="STALE_VERSION")
    if approval.status == wanted:
        return approval
    if approval.status != "PENDING":
        raise ApiError(409, "This approval was already decided")
    if approval.expires_at <= datetime.now(UTC):
        raise ApiError(409, "This request has ended. Ask for approval again")
    if approved and (failed := [f for f in policy.review_draft(session, draft) if not f.passed]):
        raise ApiError(409, f"The draft breaks rule {failed[0].rule}: {failed[0].detail}", code="POLICY_DENIED")
    approval.status, approval.decided_by, approval.reason = wanted, actor.user_id, reason
    approval.decided_at = datetime.now(UTC)
    draft.status = wanted
    approval_decided(session, approval)
    record(session, actor, f"{wanted}_DRAFT", "outreach_draft", draft.id, {"approval": str(approval.id)})
    session.flush()
    return approval


def export(session: Session, actor: Actor, draft_id: uuid.UUID, given_hash: str) -> t.OutreachDraft:
    """Everything is checked again now. The approval is used up in the same transaction."""
    draft = locked(session, draft_id)
    approval = latest_approval(session, draft.id)
    if draft.status == "EXPIRED" or draft.revision_hash != given_hash:
        raise ApiError(409, "The draft has changed. Reload it first", code="STALE_VERSION")
    if approval is None:
        raise ApiError(403, "The draft is not approved")
    if problem := policy.usable(approval, draft.revision_hash):
        raise ApiError(403, problem)
    if failed := [f for f in policy.review_draft(session, draft) if not f.passed]:
        raise ApiError(403, f"The draft breaks rule {failed[0].rule}: {failed[0].detail}", code="POLICY_DENIED")
    approval.executed_at = datetime.now(UTC)
    record(session, actor, "EXPORT_DRAFT", "outreach_draft", draft.id, {"approval": str(approval.id)})
    return draft


def latest_approval(session: Session, draft_id: uuid.UUID) -> t.Approval | None:
    return session.scalars(
        select(t.Approval).where(t.Approval.target_id == draft_id).order_by(t.Approval.created_at.desc()).limit(1)
    ).first()


def locked(session: Session, draft_id: uuid.UUID) -> t.OutreachDraft:
    draft = session.scalars(select(t.OutreachDraft).where(t.OutreachDraft.id == draft_id).with_for_update()).first()
    if draft is None:
        raise ApiError(404, "The draft was not found")
    return draft
