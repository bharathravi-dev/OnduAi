"""Steps 2 and 3, Reach and Win: what people did after an opportunity was found.

A person sends the message, gets the reply and agrees the meeting outside OnduAI, then reports it here.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import policy
from app.api.errors import ApiError
from app.auth.access import Actor
from app.models import tables as t
from app.services.audit import record
from app.services.locks import lock

# What may be reported in each stage, and the stage that follows. None: no message was sent yet.
STEPS: dict[str | None, dict[str, str]] = {
    None: {"MESSAGE_SENT": "CONTACTED"},
    "CONTACTED": {
        "MESSAGE_SENT": "CONTACTED",
        "REPLY_RECEIVED": "IN_CONVERSATION",
        "MEETING_BOOKED": "MEETING_BOOKED",
        "LOST": "LOST",
    },
    "IN_CONVERSATION": {
        "MESSAGE_SENT": "IN_CONVERSATION",
        "REPLY_RECEIVED": "IN_CONVERSATION",
        "MEETING_BOOKED": "MEETING_BOOKED",
        "WON": "WON",
        "LOST": "LOST",
    },
    "MEETING_BOOKED": {
        "MESSAGE_SENT": "MEETING_BOOKED",
        "REPLY_RECEIVED": "MEETING_BOOKED",
        "MEETING_BOOKED": "MEETING_BOOKED",  # a new time
        "MEETING_HELD": "MEETING_HELD",
        "MEETING_CANCELLED": "IN_CONVERSATION",
        "LOST": "LOST",
    },
    "MEETING_HELD": {
        "MESSAGE_SENT": "MEETING_HELD",
        "REPLY_RECEIVED": "MEETING_HELD",
        "MEETING_BOOKED": "MEETING_BOOKED",
        "WON": "WON",
        "LOST": "LOST",
    },
    "WON": {"REOPENED": "IN_CONVERSATION"},
    "LOST": {"REOPENED": "IN_CONVERSATION"},
}
TALKING = ("IN_CONVERSATION", "MEETING_BOOKED", "MEETING_HELD")


def of(session: Session, opportunity_id: uuid.UUID) -> t.Conversation | None:
    return session.scalars(select(t.Conversation).where(t.Conversation.opportunity_id == opportunity_id)).first()


def events(session: Session, conversation_id: uuid.UUID) -> list[t.ConversationEvent]:
    return list(
        session.scalars(
            select(t.ConversationEvent)
            .where(t.ConversationEvent.conversation_id == conversation_id)
            .order_by(t.ConversationEvent.created_at, t.ConversationEvent.id)
        )
    )


def to_send(session: Session, opportunity_id: uuid.UUID) -> list[t.OutreachDraft]:
    """Texts that an admin approved and someone exported, and that nobody has reported as sent."""
    return list(
        session.scalars(
            select(t.OutreachDraft)
            .where(
                t.OutreachDraft.opportunity_id == opportunity_id,
                t.OutreachDraft.id.in_(select(t.Approval.target_id).where(t.Approval.executed_at.is_not(None))),
                t.OutreachDraft.id.not_in(
                    select(t.ConversationEvent.draft_id).where(t.ConversationEvent.draft_id.is_not(None))
                ),
            )
            .order_by(t.OutreachDraft.created_at.desc())
        )
    )


def history(session: Session, opportunity_id: uuid.UUID, purpose: str) -> list[dict[str, Any]]:
    """What an agent may know before it writes. Refuses a message that does not fit the stage."""
    found = of(session, opportunity_id)
    stage = found.stage if found else None
    if stage in ("WON", "LOST"):
        raise ApiError(409, "This conversation is closed. Open it again first")
    if purpose == "FOLLOW_UP" and stage is None:
        raise ApiError(409, "Send a first message before a follow-up")
    if purpose == "MEETING_REQUEST" and stage not in TALKING:
        raise ApiError(409, "Ask for a meeting after the company has replied")
    if found is None:
        return []
    return [{"event": e.kind, "on": e.created_at.date().isoformat()} for e in events(session, found.id)]


def report(
    session: Session,
    actor: Actor,
    opportunity_id: uuid.UUID,
    *,
    kind: str,
    expected_stage: str | None,
    draft_id: uuid.UUID | None,
    meeting_at: datetime | None,
    note: str | None,
    next_step: str | None,
) -> t.Conversation:
    lock(session, actor.organisation_id, f"conversation:{opportunity_id}")
    opportunity = session.get(t.Opportunity, opportunity_id)
    if opportunity is None:
        raise ApiError(404, "The opportunity was not found")
    conversation = of(session, opportunity_id)
    stage = conversation.stage if conversation else None
    if stage != expected_stage:
        raise ApiError(409, "Someone else changed this conversation. Reload it first", code="STALE_VERSION")
    following = STEPS[stage].get(kind)
    if following is None:
        raise ApiError(409, "This step does not fit the conversation as it stands")
    if policy.private_text(note, next_step):
        raise ApiError(422, "Do not write e-mail addresses or phone numbers here")
    if (kind == "MEETING_BOOKED") != (meeting_at is not None):
        raise ApiError(422, "A booked meeting needs its time, and no other step has one")
    if (kind == "MESSAGE_SENT") != (draft_id is not None):
        raise ApiError(422, "A sent message needs its approved draft, and no other step has one")
    if kind == "MESSAGE_SENT":
        blocked = select(t.SuppressionEntry.id).where(
            t.SuppressionEntry.company_id == opportunity.company_id, t.SuppressionEntry.active
        )
        if session.scalars(blocked).first():
            raise ApiError(409, "This company must not be contacted", code="POLICY_DENIED")
        if draft_id not in {d.id for d in to_send(session, opportunity_id)}:
            raise ApiError(409, "Only an approved and exported draft can be reported as sent, and only once")
    if (
        kind == "MEETING_HELD"
        and conversation
        and conversation.meeting_at
        and conversation.meeting_at > datetime.now(UTC)
    ):
        raise ApiError(409, "The meeting has not started yet")
    if conversation is None:
        conversation = t.Conversation(
            organisation_id=actor.organisation_id, opportunity_id=opportunity_id, stage=following
        )
        session.add(conversation)
    conversation.stage, conversation.next_step = following, next_step
    if kind == "MEETING_BOOKED":
        conversation.meeting_at = meeting_at
    elif kind == "MEETING_CANCELLED":
        conversation.meeting_at = None
    session.flush()
    event = t.ConversationEvent(
        organisation_id=actor.organisation_id,
        conversation_id=conversation.id,
        user_id=actor.user_id,
        kind=kind,
        draft_id=draft_id,
        meeting_at=meeting_at,
        note=note,
    )
    session.add(event)
    if kind in ("WON", "LOST"):  # the result teaches the feedback agent, tied to the score people saw
        session.add(
            t.Feedback(
                organisation_id=actor.organisation_id,
                opportunity_id=opportunity_id,
                user_id=actor.user_id,
                outcome=kind,
                notes=note,
                score_version_id=opportunity.current_score_id,
            )
        )
    record(session, actor, kind, "conversation", conversation.id, {"from": stage, "to": following})
    session.flush()
    return conversation
