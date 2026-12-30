"""Each person's own notices."""

import uuid
from typing import Annotated, Any, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.paging import PageQuery, page
from app.auth.access import require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel

api = APIBlueprint("notices", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Notices")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]


class NoticeOut(ApiModel):
    id: uuid.UUID
    kind: Literal["RUN_FINISHED", "WATCH_EVENT", "APPROVAL_NEEDED", "APPROVAL_DECIDED"]
    message: str
    target_type: Literal["execution", "company", "outreach_draft"]
    target_id: uuid.UUID
    created_at: AwareDatetime
    read: bool


class NoticePage(ApiModel):
    items: list[NoticeOut]
    next_cursor: str | None
    total: int


class Unread(ApiModel):
    unread: int


class MarkRead(ApiModel):
    """The notices that were read. Without IDs, all of them."""

    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=100)] | None = None


def _mine() -> Any:
    return t.Notification.user_id == g.actor.user_id


def _unread(session: Session) -> int:
    return session.scalar(select(func.count()).where(_mine(), t.Notification.read_at.is_(None))) or 0


@api.get("/notifications", summary="My notices", responses={200: NoticePage}, security=BEARER)
@require()
def notices(query: PageQuery):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        table = t.Notification
        rows, cursor, total = page(session, query, select(table).where(_mine()), table.created_at, table.id)
        items = [
            NoticeOut.model_validate(
                {f: getattr(r[0], f) for f in NoticeOut.model_fields if f != "read"} | {"read": bool(r[0].read_at)}
            )
            for r in rows
        ]
    return NoticePage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


@api.get("/notifications/unread", summary="How many notices are new", responses={200: Unread}, security=BEARER)
@require()
def unread():
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        return Unread(unread=_unread(session)).model_dump(by_alias=True)


@api.post("/notifications/read", summary="Mark notices as read", responses={200: Unread}, security=BEARER)
@require()
def mark_read(body: MarkRead):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        change = update(t.Notification).where(_mine(), t.Notification.read_at.is_(None))
        if body.ids is not None:
            change = change.where(t.Notification.id.in_(body.ids))
        session.execute(change.values(read_at=func.now()))
        return Unread(unread=_unread(session)).model_dump(by_alias=True)
