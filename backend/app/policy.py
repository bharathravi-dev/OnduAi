"""What may leave OnduAI (specification sections 8 and 14). The server applies these rules; AG-015 only advises."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import tables as t

VERSION = "v1"
VERSION_ID = uuid.uuid5(uuid.UUID("5b3f7a52-2f3c-4c56-9a0e-3d5c1a7e0b11"), f"policy:{VERSION}")
RULES = [
    {"id": "P1", "text": "OnduAI never sends a message. A person may export an approved draft."},
    {"id": "P2", "text": "Every fact in a draft must have a permitted source."},
    {"id": "P3", "text": "A draft holds no private contact details and no guessed address."},
    {"id": "P4", "text": "A company that asked not to be contacted is never addressed."},
    {"id": "P5", "text": "An approval belongs to one exact text, ends after seven days and is used once."},
    {"id": "P6", "text": "A draft makes no promise and claims no existing relationship."},
]
PRIVATE = re.compile(r"[^\s@]+@[^\s@]+\.[a-z]{2,}|(?:\+|\b0)\d[\d\s().-]{7,}\d", re.I)
PROMISE = re.compile(r"\b(guarantee[ds]?|risk[- ]free|as we discussed|as agreed|our partnership with you)\b", re.I)


@dataclass(frozen=True)
class Finding:
    rule: str
    passed: bool
    detail: str


def private_text(*texts: str | None) -> bool:
    return any(PRIVATE.search(text) for text in texts if text)


def review_draft(session: Session, draft: t.OutreachDraft) -> list[Finding]:
    """The checks that need no judgement. They run before an approval is asked for and again before the export."""
    company_id = session.scalars(select(t.Opportunity.company_id).where(t.Opportunity.id == draft.opportunity_id)).one()
    blocked = session.scalars(
        select(t.SuppressionEntry.id).where(t.SuppressionEntry.company_id == company_id, t.SuppressionEntry.active)
    ).first()
    states = session.scalars(
        select(t.Evidence.permission_status)
        .join(t.DraftEvidence, t.DraftEvidence.evidence_id == t.Evidence.id)
        .where(t.DraftEvidence.draft_id == draft.id)
    ).all()
    sourced = bool(states) and all(s == "ALLOWED" for s in states)
    private, promise = private_text(draft.subject, draft.body), PROMISE.search(draft.body)
    return [
        Finding("P2", sourced, "Every source may be used" if sourced else "A source is missing or was withdrawn"),
        Finding("P3", not private, "It holds an e-mail address or phone number" if private else "No contact details"),
        Finding(
            "P4", blocked is None, "Contact is allowed" if blocked is None else "This company must not be contacted"
        ),
        Finding("P6", promise is None, f"It says “{promise[0]}”" if promise else "No promise was found"),
    ]


def usable(approval: t.Approval, revision_hash: str) -> str | None:
    """Why this approval does not allow the export now, or None."""
    if approval.status != "APPROVED":
        return "The draft is not approved"
    if approval.revision_hash != revision_hash:
        return "The text changed after it was approved"
    if approval.expires_at <= datetime.now(UTC):
        return "The approval has ended. Ask for a new one"
    if approval.executed_at is not None:
        return "This approval was already used. Ask for a new one"
    return None


def as_records(findings: list[Finding]) -> list[dict[str, Any]]:
    return [{"rule": f.rule, "passed": f.passed, "detail": f.detail} for f in findings]
