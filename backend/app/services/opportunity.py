"""Rules that turn verified records into score inputs. Python decides these, not a model."""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tables import (
    AgentExecution,
    BuyingSignal,
    Capability,
    CapabilityEvidence,
    ClaimEvidence,
    Company,
    Contact,
    Evidence,
)
from app.services.scoring import EvidenceGate, Factor

INDEPENDENT_SOURCES_FOR_FULL_MARKS = 2


@dataclass(frozen=True)
class PreparedFactor:
    factor: Factor
    value: int | None
    evidence_ids: list[uuid.UUID]
    reason: str

    def as_json(self) -> dict[str, object]:
        return {
            "factor": self.factor.value,
            "value": self.value,
            "evidenceIds": [str(i) for i in self.evidence_ids],
            "reason": self.reason,
        }


def step_down(value: float | None) -> int | None:
    """Scores move in steps of 5. Always down, so rounding never lifts a tier."""
    return None if value is None else int(value // 5) * 5


def recency(event: date | None, as_of: date, max_days: int) -> str:
    if event is None or event > as_of:
        return "UNKNOWN"
    return "CURRENT" if (as_of - event).days <= max_days else "STALE"


def excluded_by_profile(profile: dict, industry: str | None) -> bool:
    return industry is not None and any(x.lower() in industry.lower() for x in profile["exclusions"])


def evidence_gate(
    session: Session, company_id: uuid.UUID, signal_id: uuid.UUID, service_id: uuid.UUID, run: AgentExecution
) -> EvidenceGate:
    """Every condition is read from stored records at the moment of scoring."""
    company = session.get_one(Company, company_id)
    signal = session.get_one(BuyingSignal, signal_id)
    support = session.scalars(
        select(Evidence.id)
        .join(CapabilityEvidence, CapabilityEvidence.evidence_id == Evidence.id)
        .join(Capability, Capability.id == CapabilityEvidence.capability_id)
        .where(
            Capability.id == service_id,
            Capability.capability_version_id == uuid.UUID(run.snapshot["capabilityVersionId"]),
            Evidence.permission_status == "ALLOWED",
        )
    ).first()
    against = session.scalars(
        select(ClaimEvidence.evidence_id).where(
            ClaimEvidence.claim_id == signal.claim_id, ClaimEvidence.relation == "CONTRADICTS"
        )
    ).first()
    return EvidenceGate(
        identity_verified=company.identity_status == "VERIFIED",
        has_current_verified_signal=signal.company_id == company_id and signal.status == "VERIFIED",
        capability_supported=support is not None,
        material_contradiction=against is not None,
    )


def prepare_factors(
    *,
    company: Company,
    employees: int | None,
    company_evidence: list[uuid.UUID],
    signal: BuyingSignal,
    signal_evidence: Iterable[Evidence],
    match: dict,
    profile: dict,
    as_of: date,
    max_days: int,
    contact: Contact | None = None,
) -> list[PreparedFactor]:
    sources = list(signal_evidence)
    ids = [e.id for e in sources]
    match_ids = [uuid.UUID(str(i)) for i in match["evidenceIds"]]
    urgency, when = event_urgency(signal, as_of, max_days)

    criteria: list[bool] = []
    if profile["industries"]:
        criteria.append(_listed(profile["industries"], company.industry))
    if profile["geographies"]:
        criteria.append(_listed(profile["geographies"], company.geography))
    if profile["minEmployees"] is not None or profile["maxEmployees"] is not None:
        low, high = profile["minEmployees"] or 0, profile["maxEmployees"] or float("inf")
        criteria.append(employees is not None and low <= employees <= high)
    met = step_down(100 * sum(criteria) / len(criteria)) if criteria else None

    contents = {e.content_hash for e in sources}  # copies of one article count once
    primary = any(e.publisher == company.canonical_domain or e.source_type == "TENDER" for e in sources)
    best = 100 if len(contents) >= INDEPENDENT_SOURCES_FOR_FULL_MARKS else 90
    quality = best if primary else 50
    return [
        PreparedFactor(Factor.SERVICE_MATCH, step_down(match["matchScore"]), match_ids, match["matchingReason"]),
        PreparedFactor(
            Factor.SIGNAL_STRENGTH,
            step_down(float(signal.strength)) if signal.strength is not None else None,
            ids,
            signal.title,
        ),
        PreparedFactor(
            Factor.ICP_MATCH,
            met if company_evidence else None,
            company_evidence,
            f"{sum(criteria)} of {len(criteria)} profile criteria are met",
        ),
        PreparedFactor(Factor.URGENCY, urgency, ids, when),
        _contact_access(contact),
        PreparedFactor(
            Factor.EVIDENCE_QUALITY, quality, ids, "Primary source" if primary else "Reported by others only"
        ),
    ]


def event_urgency(signal: BuyingSignal, as_of: date, max_days: int) -> tuple[int, str]:
    age = (as_of - signal.event_date).days if signal.event_date else None
    if age is None or age < 0 or age > max_days:
        return 0, "No current event date"
    if signal.type == "PROCUREMENT":
        return 100, "An open request for proposals"
    if age <= 30:
        return 75, f"The event was {age} days ago"
    return 50, f"The event was {age} days ago; timing is unclear"


def _contact_access(contact: Contact | None) -> PreparedFactor:
    """Full marks need an authorised way to reach the person. OnduAI has none, so 75 is the most it can say."""
    if contact is None or contact.evidence_id is None:
        return PreparedFactor(Factor.CONTACT_ACCESS, None, [], "No contact with a source is known")
    named = contact.status == "VERIFIED"
    why = "A current professional is known" if named else "Only the role is known"
    return PreparedFactor(
        Factor.CONTACT_ACCESS, 75 if named else 50, [contact.evidence_id], f"{why}: {contact.designation}"
    )


def _listed(allowed: list[str], value: str | None) -> bool:
    return value is not None and value.lower() in {a.lower() for a in allowed}
