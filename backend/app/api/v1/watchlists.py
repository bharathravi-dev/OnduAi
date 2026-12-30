"""Companies we keep an eye on. Changes are shown in the app only."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AfterValidator, AwareDatetime
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.v1.assist import accepted
from app.api.v1.campaigns import RunAccepted
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel
from app.services import watching
from app.services.audit import record
from app.services.locks import lock

api = APIBlueprint("watchlists", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Watched companies")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]


def _zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ValueError, KeyError, OSError):
        raise ValueError("is not a known time zone, such as Asia/Kolkata") from None
    return value


class NewWatch(ApiModel):
    company_id: uuid.UUID
    cadence: Literal["DAILY", "WEEKLY"] = "DAILY"
    timezone: Annotated[str, AfterValidator(_zone)]


class WatchChange(ApiModel):
    active: bool


class WatchPath(ApiModel):
    watchlist_id: uuid.UUID


class FoundEvent(ApiModel):
    id: uuid.UUID
    title: str
    event_date: str | None
    verification_status: str
    found_at: AwareDatetime


class WatchOut(ApiModel):
    id: uuid.UUID
    company_id: uuid.UUID
    company_name: str
    cadence: str
    timezone: str
    active: bool
    last_success_at: AwareDatetime | None
    next_run_at: AwareDatetime | None
    found: list[FoundEvent]


class WatchList(ApiModel):
    items: list[WatchOut]


def _session() -> Any:
    return tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id)


def _out(session: Session, watch: t.Watchlist) -> WatchOut:
    events = session.scalars(
        select(t.BuyingSignal)
        .join(t.Claim, t.Claim.id == t.BuyingSignal.claim_id)
        .join(t.AgentExecution, t.AgentExecution.id == t.Claim.execution_id)
        .where(
            t.BuyingSignal.company_id == watch.company_id,
            t.AgentExecution.snapshot["kind"].astext == "WATCH",
        )
        .order_by(t.BuyingSignal.created_at.desc())
        .limit(10)
    )
    return WatchOut(
        id=watch.id,
        company_id=watch.company_id,
        company_name=session.get_one(t.Company, watch.company_id).legal_name,
        cadence=watch.cadence,
        timezone=watch.timezone,
        active=watch.active,
        last_success_at=watch.last_success_at,
        next_run_at=watch.next_run_at if watch.active else None,
        found=[
            FoundEvent(
                id=e.id,
                title=e.title,
                event_date=e.event_date.isoformat() if e.event_date else None,
                verification_status=e.status,
                found_at=e.created_at,
            )
            for e in events
        ],
    )


def _watch(session: Session, watchlist_id: uuid.UUID) -> t.Watchlist:
    row = session.scalars(select(t.Watchlist).where(t.Watchlist.id == watchlist_id).with_for_update()).first()
    if row is None:
        raise ApiError(404, "The watched company was not found")
    return row


@api.get("/watchlists", summary="Watched companies", responses={200: WatchList}, security=BEARER)
@require()
def watchlists():
    with _session() as session:
        rows = session.scalars(select(t.Watchlist).order_by(t.Watchlist.created_at, t.Watchlist.id).limit(100)).all()
        items = [_out(session, w) for w in rows]
    return WatchList(items=items).model_dump(mode="json", by_alias=True)


@api.post("/watchlists", summary="Watch a company", responses={201: WatchOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def watch(body: NewWatch):
    """The first check starts at once. A company is watched once, so asking again changes the same watch."""
    settings, now = current_app.extensions["onduai"].settings, datetime.now(UTC)
    with _session() as session:
        lock(session, g.actor.organisation_id, "watchlists")
        if session.get(t.Company, body.company_id) is None:
            raise ApiError(404, "The company was not found")
        row = session.scalars(
            select(t.Watchlist).where(t.Watchlist.company_id == body.company_id).with_for_update()
        ).first()
        same = row is not None and (row.active, row.cadence, row.timezone) == (True, body.cadence, body.timezone)
        if row is None:
            active = session.scalar(select(func.count()).select_from(t.Watchlist)) or 0
            if active >= 100:
                raise ApiError(409, "At most 100 companies can be watched")
            row = t.Watchlist(organisation_id=g.actor.organisation_id, company_id=body.company_id, next_run_at=now)
            session.add(row)
        if not same:
            row.active, row.cadence, row.timezone = True, body.cadence, body.timezone
            session.flush()
            watching.schedule(session, settings, row, g.actor.user_id, now)
            record(session, g.actor, "WATCH_COMPANY", "watchlist", row.id, {"cadence": body.cadence})
        session.flush()
        return _out(session, row).model_dump(mode="json", by_alias=True), 201


@api.patch("/watchlists/<uuid:watchlist_id>", summary="Pause or continue", responses={200: WatchOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def change(path: WatchPath, body: WatchChange):
    settings = current_app.extensions["onduai"].settings
    with _session() as session:
        row = _watch(session, path.watchlist_id)
        if row.active != body.active:
            row.active = body.active
            if body.active:
                watching.schedule(session, settings, row, g.actor.user_id, datetime.now(UTC))
            else:
                watching.stop_waiting(session, row.id)
            action = "CONTINUE_WATCH" if body.active else "PAUSE_WATCH"
            record(session, g.actor, action, "watchlist", row.id, {})
            session.flush()
        return _out(session, row).model_dump(mode="json", by_alias=True)


@api.post("/watchlists/<uuid:watchlist_id>/check", summary="Check now", responses={202: RunAccepted}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def check(path: WatchPath):
    with _session() as session:
        row = _watch(session, path.watchlist_id)
        if not row.active:
            raise ApiError(409, "Continue watching first")
        running = session.scalars(
            select(t.AgentExecution.id).where(
                t.AgentExecution.status == "RUNNING",
                t.AgentExecution.snapshot["input"]["watchlistId"].astext == str(row.id),
            )
        ).first()
        if running:
            raise ApiError(409, "A check is running already")
        settings = current_app.extensions["onduai"].settings
        return accepted(watching.schedule(session, settings, row, g.actor.user_id, datetime.now(UTC)))
