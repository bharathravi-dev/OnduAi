"""Whether old data is deleted, and after how long. Off until an admin turns it on."""

from typing import Annotated

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field

from app.auth.access import Role, require
from app.db import tenant_session
from app.schemas.contracts import ApiModel
from app.services import retention as service

api = APIBlueprint("retention", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Settings")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
Days = Annotated[int, Field(ge=30, le=3650)]


class Deleted(ApiModel):
    companies: int
    opportunities: int
    drafts: int
    runs: int
    sources: int
    documents: int
    notices: int


class DeletionRun(ApiModel):
    at: AwareDatetime
    counts: Deleted


class RetentionOut(ApiModel):
    enabled: bool
    days: int
    chosen_at: AwareDatetime | None
    last_run: DeletionRun | None


class RetentionChoice(ApiModel):
    enabled: bool
    days: Days
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class PreviewQuery(ApiModel):
    days: Days


def _out() -> dict[str, object]:
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row, run = service.latest(session), service.last_run(session)
        return RetentionOut(
            enabled=row.enabled if row else False,
            days=row.days if row else service.DEFAULT_DAYS,
            chosen_at=row.created_at if row else None,
            last_run=DeletionRun(at=run.created_at, counts=Deleted.model_validate(run.counts)) if run else None,
        ).model_dump(mode="json", by_alias=True)


@api.get("/retention", summary="Whether old data is deleted", responses={200: RetentionOut}, security=BEARER)
@require(Role.ADMIN)
def retention():
    return _out()


@api.put("/retention", summary="Turn deletion on or off", responses={200: RetentionOut}, security=BEARER)
@require(Role.ADMIN)
def choose_retention(body: RetentionChoice):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        service.choose(session, g.actor, body.enabled, body.days, body.reason)
    return _out()


@api.get("/retention/preview", summary="What would be deleted now", responses={200: Deleted}, security=BEARER)
@require(Role.ADMIN)
def preview_retention(query: PreviewQuery):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        return Deleted.model_validate(service.preview(session, query.days)).model_dump(by_alias=True)
