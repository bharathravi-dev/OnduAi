"""Steps 2 and 3, Reach and Win: conversations and meetings. People report them; nothing is sent or booked here."""

import uuid
from typing import Annotated, Any, Literal

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.paging import PageQuery, page
from app.api.v1.opportunities import OpportunityPath
from app.api.v1.outreach import Channel, Purpose
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel
from app.services import conversations

api = APIBlueprint("conversations", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Reach and Win")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
Stage = Literal["CONTACTED", "IN_CONVERSATION", "MEETING_BOOKED", "MEETING_HELD", "WON", "LOST"]
Step = Literal[
    "MESSAGE_SENT", "REPLY_RECEIVED", "MEETING_BOOKED", "MEETING_HELD", "MEETING_CANCELLED", "WON", "LOST", "REOPENED"
]


class NewStep(ApiModel):
    kind: Step
    expected_stage: Stage | None
    draft_id: uuid.UUID | None = None
    meeting_at: AwareDatetime | None = None
    note: Annotated[str, Field(max_length=1000)] | None = None
    next_step: Annotated[str, Field(max_length=300)] | None = None


class StepOut(ApiModel):
    id: uuid.UUID
    kind: Step
    by: str
    at: AwareDatetime
    meeting_at: AwareDatetime | None
    note: str | None


class SendableDraft(ApiModel):
    id: uuid.UUID
    channel: Channel
    purpose: Purpose
    revision: int


class ConversationOut(ApiModel):
    stage: Stage | None  # null: nobody has written to the company yet
    meeting_at: AwareDatetime | None
    next_step: str | None
    possible_steps: list[Step]
    sendable: list[SendableDraft]
    steps: list[StepOut]


class ConversationItem(ApiModel):
    opportunity_id: uuid.UUID
    company_name: str
    event: str
    stage: Stage
    meeting_at: AwareDatetime | None
    next_step: str | None
    updated_at: AwareDatetime


class ConversationPage(ApiModel):
    items: list[ConversationItem]
    next_cursor: str | None
    total: int


class ConversationQuery(PageQuery):
    stage: Stage | None = None
    group: Literal["REACH", "WIN"] | None = None


GROUPS = {"REACH": ("CONTACTED", "IN_CONVERSATION"), "WIN": ("MEETING_BOOKED", "MEETING_HELD", "WON", "LOST")}


def _session() -> Any:
    return tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id)


def _out(session: Session, opportunity_id: uuid.UUID) -> dict[str, Any]:
    if session.get(t.Opportunity, opportunity_id) is None:
        raise ApiError(404, "The opportunity was not found")
    found = conversations.of(session, opportunity_id)
    names: dict[uuid.UUID, str] = {i: n for i, n in session.execute(select(t.User.id, t.User.display_name))}
    drafts = conversations.to_send(session, opportunity_id)
    possible = [
        kind for kind in conversations.STEPS[found.stage if found else None] if kind != "MESSAGE_SENT" or drafts
    ]
    return ConversationOut(
        stage=found.stage if found else None,
        meeting_at=found.meeting_at if found else None,
        next_step=found.next_step if found else None,
        possible_steps=possible,
        sendable=[SendableDraft(id=d.id, channel=d.channel, purpose=d.purpose, revision=d.revision_no) for d in drafts],
        steps=[
            StepOut(id=e.id, kind=e.kind, by=names[e.user_id], at=e.created_at, meeting_at=e.meeting_at, note=e.note)
            for e in (conversations.events(session, found.id) if found else [])
        ],
    ).model_dump(mode="json", by_alias=True)


@api.get(
    "/opportunities/<uuid:opportunity_id>/conversation",
    summary="How far the conversation is",
    responses={200: ConversationOut},
    security=BEARER,
)
@require()
def conversation(path: OpportunityPath):
    with _session() as session:
        return _out(session, path.opportunity_id)


@api.post(
    "/opportunities/<uuid:opportunity_id>/conversation",
    summary="Report the next step of a conversation",
    responses={201: ConversationOut},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def report_step(path: OpportunityPath, body: NewStep):
    with _session() as session:
        conversations.report(
            session,
            g.actor,
            path.opportunity_id,
            kind=body.kind,
            expected_stage=body.expected_stage,
            draft_id=body.draft_id,
            meeting_at=body.meeting_at,
            note=(body.note or "").strip() or None,
            next_step=(body.next_step or "").strip() or None,
        )
        return _out(session, path.opportunity_id), 201


@api.get("/conversations", summary="List conversations", responses={200: ConversationPage}, security=BEARER)
@require()
def list_conversations(query: ConversationQuery):
    statement = (
        select(t.Conversation, t.Company.legal_name, t.BuyingSignal.title)
        .join(t.Opportunity, t.Opportunity.id == t.Conversation.opportunity_id)
        .join(t.Company, t.Company.id == t.Opportunity.company_id)
        .join(t.BuyingSignal, t.BuyingSignal.id == t.Opportunity.signal_id)
    )
    if query.stage:
        statement = statement.where(t.Conversation.stage == query.stage)
    if query.group:
        statement = statement.where(t.Conversation.stage.in_(GROUPS[query.group]))
    with _session() as session:
        rows, cursor, total = page(session, query, statement, t.Conversation.created_at, t.Conversation.id)
        items = [
            ConversationItem(
                opportunity_id=c.opportunity_id,
                company_name=name,
                event=title,
                stage=c.stage,
                meeting_at=c.meeting_at,
                next_step=c.next_step,
                updated_at=c.updated_at,
            )
            for c, name, title, *_page in rows
        ]
    return ConversationPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)
