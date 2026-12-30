"""Steps 2 and 3, Reach and Win: from an approved message to a meeting and a result."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.db import tenant_session
from app.models import tables as t
from app.seed import fixed_id

ORG = fixed_id("org")


@pytest.fixture
def talk(post, get, finish, opportunity, owner_engine):
    """An opportunity without a conversation, and short names for what people do with it."""
    from sqlalchemy.orm import Session

    found = opportunity()

    class Talk:
        id = found["id"]
        company = found["company"]["id"]
        url = f"/opportunities/{found['id']}/conversation"

        def now(self):
            return get(self.url)

        def draft(self, purpose="FIRST_MESSAGE"):
            return post(f"/opportunities/{self.id}/outreach", {"recipientRole": "Head of IT", "purpose": purpose})

        def export(self, purpose="FIRST_MESSAGE"):
            run = finish(self.draft(purpose))
            draft = get(f"/outreach-drafts/{run['result']['id']}")
            exact = {"revisionHash": draft["revisionHash"]}
            approval = post(f"/outreach-drafts/{draft['id']}/request-approval", exact).get_json()
            post(f"/approvals/{approval['id']}/approve", exact | {"reason": "Fine"}, "ADMIN")
            assert post(f"/outreach-drafts/{draft['id']}/export", exact).status_code == 200
            return draft

        def step(self, kind, role="SALES", **more):
            return post(self.url, {"kind": kind, "expectedStage": self.now()["stage"]} | more, role)

    def clear():  # tests share the sample companies
        with Session(owner_engine) as session, session.begin():
            session.connection().exec_driver_sql(f"SELECT set_config('app.organisation_id', '{ORG}', true)")
            session.execute(delete(t.ConversationEvent).where(t.ConversationEvent.organisation_id == ORG))
            session.execute(delete(t.Conversation).where(t.Conversation.organisation_id == ORG))

    clear()
    yield Talk()
    clear()


def test_from_the_first_message_to_a_won_customer(talk, get, engine):
    assert talk.now()["stage"] is None and talk.now()["possibleSteps"] == []
    before = get("/analytics")
    draft = talk.export()
    assert [d["id"] for d in talk.now()["sendable"]] == [draft["id"]]
    sent = talk.step("MESSAGE_SENT", draftId=draft["id"], nextStep="Look for a reply on Friday")
    assert (sent.status_code, sent.get_json()["stage"]) == (201, "CONTACTED")
    assert talk.now()["nextStep"] == "Look for a reply on Friday" and talk.now()["sendable"] == []

    follow = talk.export("FOLLOW_UP")
    assert follow["purpose"] == "FOLLOW_UP" and "following up once" in follow["body"]
    assert talk.step("MESSAGE_SENT", draftId=follow["id"]).status_code == 201
    assert talk.step("REPLY_RECEIVED", note="They plan the work for March").get_json()["stage"] == "IN_CONVERSATION"
    invite = talk.export("MEETING_REQUEST")
    assert "Thank you for your reply" in invite["body"] and invite["subject"].startswith("A time to talk")

    soon = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    booked = talk.step("MEETING_BOOKED", meetingAt=soon).get_json()
    assert booked["stage"] == "MEETING_BOOKED" and booked["meetingAt"]
    assert talk.step("MEETING_HELD").status_code == 409  # it is still ahead
    with tenant_session(engine, ORG) as session:
        session.execute(update(t.Conversation).values(meeting_at=datetime.now(UTC) - timedelta(hours=1)))
    assert talk.step("MEETING_HELD").get_json()["stage"] == "MEETING_HELD"
    assert talk.step("WON", note="Signed").get_json()["stage"] == "WON"
    assert [s["kind"] for s in talk.now()["steps"]] == [
        "MESSAGE_SENT",
        "MESSAGE_SENT",
        "REPLY_RECEIVED",
        "MEETING_BOOKED",
        "MEETING_HELD",
        "WON",
    ]
    after = get("/analytics")
    assert after["conversations"] == {"WON": 1}
    assert after["meetingsBooked"] == before["meetingsBooked"] + 1
    with tenant_session(engine, ORG) as session:
        rows = session.scalars(select(t.Feedback.outcome).where(t.Feedback.opportunity_id == uuid.UUID(talk.id))).all()
    assert "WON" in rows
    assert get("/conversations?group=WIN")["items"][0]["opportunityId"] == talk.id
    assert get("/conversations?group=REACH")["items"] == []


def test_only_an_exported_draft_counts_as_sent(talk, finish, get):
    run = finish(talk.draft())
    assert talk.step("MESSAGE_SENT", draftId=run["result"]["id"]).status_code == 409
    assert talk.step("MESSAGE_SENT").status_code == 422
    draft = talk.export()
    assert talk.step("MESSAGE_SENT", draftId=draft["id"]).status_code == 201
    assert talk.step("MESSAGE_SENT", draftId=draft["id"]).status_code == 409  # one text, one message


def test_steps_out_of_order_and_private_details_are_refused(talk, post):
    for purpose in ("FOLLOW_UP", "MEETING_REQUEST"):
        assert talk.draft(purpose).status_code == 409
    assert talk.step("REPLY_RECEIVED").status_code == 409
    draft = talk.export()
    talk.step("MESSAGE_SENT", draftId=draft["id"])
    assert talk.draft("MEETING_REQUEST").status_code == 409  # nobody has replied
    assert talk.step("MEETING_BOOKED").status_code == 422
    assert talk.step("REPLY_RECEIVED", note="Write to asha@example.com").status_code == 422
    assert talk.step("REPLY_RECEIVED", role="VIEWER").status_code == 403
    stale = post(talk.url, {"kind": "REPLY_RECEIVED", "expectedStage": "MEETING_BOOKED"})
    assert stale.status_code == 409 and stale.get_json()["error"]["code"] == "STALE_VERSION"
    assert talk.step("LOST").status_code == 201
    assert talk.draft().status_code == 409
    assert talk.step("REOPENED").get_json()["stage"] == "IN_CONVERSATION"


def test_a_company_that_said_no_is_not_written_to(talk, post):
    draft, block = talk.export(), f"/companies/{talk.company}/no-contact"
    post(block, {"active": True, "reason": "They asked us"}, method="put")
    try:
        assert talk.step("MESSAGE_SENT", draftId=draft["id"]).status_code == 409
    finally:
        post(block, {"active": False, "reason": "Test over"}, method="put")


def test_a_cancelled_meeting_goes_back_to_the_conversation(talk):
    draft = talk.export()
    talk.step("MESSAGE_SENT", draftId=draft["id"])
    talk.step("MEETING_BOOKED", meetingAt=(datetime.now(UTC) + timedelta(days=1)).isoformat())
    state = talk.step("MEETING_CANCELLED").get_json()
    assert (state["stage"], state["meetingAt"]) == ("IN_CONVERSATION", None)
