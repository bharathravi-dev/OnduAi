"""Watched companies. The next check is always one queued job, so no separate scheduler is needed."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import tables as t
from app.schemas.contracts import RunMode
from app.services.assist import queue_assist
from app.tools.fixtures.adapter import FixtureAdapter

FIRST_LOOK = timedelta(days=30)
OVERLAP = timedelta(days=2)  # a page can appear a little after its date; repeats are removed
TYPES = {"JOB_POSTING": "HIRING", "TENDER": "PROCUREMENT"}


def next_time(cadence: str, timezone: str, now: datetime) -> datetime:
    """The same time of day in the watch's own time zone, also when the clocks change."""
    local = now.astimezone(ZoneInfo(timezone))
    return (local + timedelta(days=7 if cadence == "WEEKLY" else 1)).astimezone(UTC)


def schedule(
    session: Session,
    settings: Settings,
    watch: t.Watchlist,
    requested_by: uuid.UUID,
    when: datetime,
) -> t.AgentExecution:
    """Replace the waiting check of this watch, if there is one, by a check at `when`."""
    stop_waiting(session, watch.id)
    fixture = settings.data_mode == "fixture"
    until = FixtureAdapter().as_of_time if fixture else when
    since = (watch.last_success_at - OVERLAP) if watch.last_success_at else until - FIRST_LOOK
    keys = session.scalars(
        select(t.BuyingSignal.event_key)
        .where(t.BuyingSignal.company_id == watch.company_id)
        .order_by(t.BuyingSignal.created_at.desc())
        .limit(100)
    ).all()
    watch.next_run_at = when
    return queue_assist(
        session,
        settings,
        organisation_id=watch.organisation_id,
        requested_by=requested_by,
        key=f"watch:{watch.id}:{uuid.uuid4()}",
        kind="WATCH",
        request={
            "watchlistId": str(watch.id),
            "companyIds": [str(watch.company_id)],
            "since": since.isoformat(),
            "until": until.isoformat(),
            "knownEventKeys": list(keys),
        },
        mode=RunMode(settings.data_mode.upper()),
        as_of=until,
        run_after=when,
    )


def waiting(watch_id: uuid.UUID) -> Any:
    return (
        t.AgentExecution.status == "QUEUED",
        t.AgentExecution.snapshot["kind"].astext == "WATCH",
        t.AgentExecution.snapshot["input"]["watchlistId"].astext == str(watch_id),
    )


def stop_waiting(session: Session, watch_id: uuid.UUID) -> None:
    now = datetime.now(UTC)
    ids = session.scalars(
        update(t.AgentExecution)
        .where(*waiting(watch_id))
        .values(status="CANCELLED", finished_at=now, cancel_requested_at=now)
        .returning(t.AgentExecution.id)
    ).all()
    tasks = select(t.AgentTask.id).where(t.AgentTask.execution_id.in_(ids))
    session.execute(update(t.Job).where(t.Job.task_id.in_(tasks), t.Job.status == "READY").values(status="CANCELLED"))
    session.execute(update(t.AgentTask).where(t.AgentTask.execution_id.in_(ids)).values(status="CANCELLED"))


def after_check(session: Session, settings: Settings, run: t.AgentExecution, as_of: datetime) -> None:
    """The place reached moves on only if this check finished. A failed check looks at the same period again."""
    watch = session.scalars(
        select(t.Watchlist).where(t.Watchlist.id == uuid.UUID(run.snapshot["input"]["watchlistId"])).with_for_update()
    ).one()
    if run.status == "COMPLETED":
        watch.last_success_at = as_of
    if watch.active:
        schedule(
            session, settings, watch, run.requested_by, next_time(watch.cadence, watch.timezone, datetime.now(UTC))
        )


def known_sources(session: Session, company_id: uuid.UUID) -> set[str]:
    """Content of every source that already belongs to an event of this company."""
    return set(
        session.scalars(
            select(t.Evidence.content_hash)
            .join(t.ClaimEvidence, t.ClaimEvidence.evidence_id == t.Evidence.id)
            .join(t.Claim, t.Claim.id == t.ClaimEvidence.claim_id)
            .join(t.BuyingSignal, t.BuyingSignal.claim_id == t.Claim.id)
            .where(t.BuyingSignal.company_id == company_id)
        )
    )


def as_signal(change: dict[str, Any], source: t.Evidence) -> dict[str, Any]:
    """AG-013 returns no title or type, so they come from the source and not from the agent."""
    return {
        "signalType": TYPES.get(source.source_type, "OTHER"),
        "title": source.title,
        "description": change["description"],
        "eventDate": change["eventDate"],
        "day": date.fromisoformat(change["eventDate"]) if change["eventDate"] else None,
        "strength": change["materiality"],
    }


def saved_signals(session: Session, run_id: uuid.UUID, company_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(t.BuyingSignal)
        .join(t.Claim, t.Claim.id == t.BuyingSignal.claim_id)
        .where(t.Claim.execution_id == run_id, t.BuyingSignal.company_id == company_id)
        .order_by(t.BuyingSignal.id)
    )
    return [
        {
            "signalType": s.type,
            "title": s.title,
            "description": s.description,
            "eventDate": s.event_date.isoformat() if s.event_date else None,
            "strength": float(s.strength) if s.strength is not None else None,
        }
        for s in rows
    ]
