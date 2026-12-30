"""Notices inside the app. Nothing is sent outside. The caller saves them together with the event itself."""

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import tables as t

ENDED = {
    "COMPLETED": "is done",
    "PARTIAL": "is partly done. Some steps failed",
    "FAILED": "failed",
}
RUNS = {
    "FIND": "Your internet search",
    "DRAFT_SERVICES": "The draft of your services",
    "DRAFT_PROFILE": "The draft of a customer profile",
    "DRAFT_OUTREACH": "The draft of a message",
    "LEARN": "The look at your feedback",
}


def notify(
    session: Session,
    organisation_id: uuid.UUID,
    people: Iterable[uuid.UUID],
    *,
    kind: str,
    event_key: str,
    message: str,
    target: tuple[str, uuid.UUID],
) -> None:
    """The same event again changes nothing."""
    for user_id in dict.fromkeys(people):
        session.execute(
            insert(t.Notification)
            .values(
                organisation_id=organisation_id,
                user_id=user_id,
                kind=kind,
                event_key=event_key,
                message=message,
                target_type=target[0],
                target_id=target[1],
            )
            .on_conflict_do_nothing(index_elements=["organisation_id", "user_id", "event_key"])
        )


def run_ended(session: Session, run: t.AgentExecution) -> None:
    """Tells the person who asked for the run. They know about a run they cancelled. A watch tells its events, and
    advice on a draft belongs to the request for approval."""
    kind = run.snapshot.get("kind", "CAMPAIGN")
    if run.status not in ENDED or kind in ("WATCH", "REVIEW_DRAFT"):
        return
    message = f"{_name(session, run, kind)} {ENDED[run.status]}."
    if kind == "CAMPAIGN":
        good = session.scalar(
            select(func.count()).where(
                t.OpportunityScore.execution_id == run.id, t.OpportunityScore.tier.in_(("HOT", "WARM"))
            )
        )
        message += f" Hot and warm opportunities: {good}."
    notify(
        session,
        run.organisation_id,
        [run.requested_by],
        kind="RUN_FINISHED",
        event_key=f"run:{run.id}",
        message=message,
        target=("execution", run.id),
    )


def _name(session: Session, run: t.AgentExecution, kind: str) -> str:
    if kind != "CAMPAIGN" or run.campaign_id is None:
        return RUNS.get(kind, "Your run")
    return f"The campaign \u201c{session.get_one(t.Campaign, run.campaign_id).name}\u201d"


def watch_events(session: Session, run: t.AgentExecution, company_id: uuid.UUID, signal_ids: list[uuid.UUID]) -> None:
    """Only events whose source was checked."""
    company = session.get_one(t.Company, company_id)
    for signal in session.scalars(select(t.BuyingSignal).where(t.BuyingSignal.id.in_(signal_ids))):
        notify(
            session,
            run.organisation_id,
            [run.requested_by],
            kind="WATCH_EVENT",
            event_key=f"signal:{signal.id}",
            message=f"{company.legal_name}: {signal.title}",
            target=("company", company_id),
        )


def approval_needed(session: Session, approval: t.Approval) -> None:
    admins = session.scalars(
        select(t.User.id).where(t.User.role == "ADMIN", t.User.active, t.User.id != approval.requested_by)
    )
    notify(
        session,
        approval.organisation_id,
        admins,
        kind="APPROVAL_NEEDED",
        event_key=f"approval:{approval.id}",
        message="A message draft waits for your approval.",
        target=("outreach_draft", approval.target_id),
    )


def approval_decided(session: Session, approval: t.Approval) -> None:
    if approval.decided_by == approval.requested_by:
        return
    notify(
        session,
        approval.organisation_id,
        [approval.requested_by],
        kind="APPROVAL_DECIDED",
        event_key=f"decision:{approval.id}",
        message=f"Your message draft was {approval.status.lower()}.",
        target=("outreach_draft", approval.target_id),
    )
