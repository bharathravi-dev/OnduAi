"""Scoring an old opportunity again, and notices inside the app."""

import uuid

import pytest
from sqlalchemy import update

from app.db import tenant_session
from app.models import tables as t
from app.seed import fixed_id

ORG = fixed_id("org")
FIRST = str(fixed_id("scoring:1"))
OTHER = {
    "SERVICE_MATCH": 40, "SIGNAL_STRENGTH": 20, "ICP_MATCH": 10, "URGENCY": 10, "CONTACT_ACCESS": 10,
    "EVIDENCE_QUALITY": 10,
}  # fmt: skip


@pytest.fixture
def config(post):
    def make(weights=OTHER, approve=True):
        made = post("/scoring-configs", {"weights": weights}, "ADMIN").get_json()
        if approve:
            url = f"/scoring-configs/{made['id']}/approve"
            reply = post(url, {"version": made["version"], "reason": "The team agreed"}, "ADMIN")
            assert reply.get_json()["status"] == "APPROVED"
        return made

    return make


def by_hand(detail, weights):
    values = {f["factor"]: f["value"] or 0 for f in detail["score"]["factors"]}
    return round(sum(weights[k] * v / 100 for k, v in values.items()) + 1e-9, 1)


def test_an_opportunity_is_scored_again_and_the_old_score_stays(post, get, opportunity, config):
    found = opportunity(optional=("AG-010",))
    before, made = get(f"/opportunities/{found['id']}"), config()
    body, key = {"scoringConfigId": made["id"]}, uuid.uuid4().hex
    reply = post(f"/opportunities/{found['id']}/rescore", body, key=key)
    assert reply.status_code == 202, reply.get_json()
    after = get(f"/opportunities/{found['id']}")
    assert after["score"]["value"] == by_hand(before, OTHER)
    assert after["score"]["scoringVersion"] == made["version"]
    assert after["score"]["version"] == before["score"]["version"] + 1
    assert [f["value"] for f in after["score"]["factors"]] == [f["value"] for f in before["score"]["factors"]]
    assert {f["factor"]: f["weight"] for f in after["score"]["factors"]} == OTHER
    assert [s["id"] for s in after["scores"]][:2] == [after["score"]["id"], before["score"]["id"]]
    assert after["vendors"] == before["vendors"]  # found by the earlier run

    # The same request again gives the same run. The run says what it made, without any agent.
    again = post(f"/opportunities/{found['id']}/rescore", body, key=key).get_json()
    assert again["executionId"] == reply.get_json()["executionId"]
    run = get(f"/executions/{again['executionId']}")
    assert (run["kind"], run["status"], run["tasks"]) == ("RESCORE", "COMPLETED", [])
    assert run["result"]["id"] == found["id"]

    # Back to the first settings gives exactly the first score, also from a second new score.
    post(f"/opportunities/{found['id']}/rescore", {"scoringConfigId": FIRST})
    back = get(f"/opportunities/{found['id']}")
    assert (back["score"]["value"], back["score"]["tier"]) == (before["score"]["value"], before["score"]["tier"])
    assert back["vendors"] == before["vendors"]


def test_a_withdrawn_source_makes_its_factors_unknown(post, get, opportunity, config, engine):
    found = opportunity()
    url = f"/opportunities/{found['id']}"
    detail = get(url)
    urgent = next(f for f in detail["score"]["factors"] if f["factor"] == "URGENCY")
    ids = [uuid.UUID(i) for i in urgent["evidenceIds"]]

    def permit(status):
        with tenant_session(engine, ORG) as session:
            session.execute(update(t.Evidence).where(t.Evidence.id.in_(ids)).values(permission_status=status))

    permit("REVOKED")
    try:
        assert post(f"{url}/rescore", {"scoringConfigId": FIRST}).status_code == 202
        after = get(url)
    finally:
        permit("ALLOWED")
    values = {f["factor"]: f["value"] for f in after["score"]["factors"]}
    assert values["URGENCY"] is None and values["SIGNAL_STRENGTH"] is None
    assert after["score"]["tier"] == "NEEDS_RESEARCH" and not after["score"]["evidenceGatePassed"]


def test_an_old_event_no_longer_passes(post, get, opportunity, engine):
    found = opportunity()
    url = f"/opportunities/{found['id']}"
    signal = uuid.UUID(get(url)["signal"]["id"])
    with tenant_session(engine, ORG) as session:
        row = session.get_one(t.BuyingSignal, signal)
        day, row.event_date = row.event_date, row.event_date.replace(year=row.event_date.year - 1)
    try:
        post(f"{url}/rescore", {"scoringConfigId": FIRST})
        after = get(url)
    finally:
        with tenant_session(engine, ORG) as session:
            session.get_one(t.BuyingSignal, signal).event_date = day
    assert {f["factor"]: f["value"] for f in after["score"]["factors"]}["URGENCY"] == 0
    assert after["score"]["tier"] == "NEEDS_RESEARCH"


def test_who_may_change_weights_and_which_are_refused(post, opportunity, config, client, sign_in):
    assert post("/scoring-configs", {"weights": OTHER}, "SALES").status_code == 403
    assert post("/scoring-configs", {"weights": OTHER | {"URGENCY": 11}}, "ADMIN").status_code == 422
    assert post("/scoring-configs", {"weights": OTHER | {"URGENCY": -10, "ICP_MATCH": 30}}, "ADMIN").status_code == 422
    draft, found = config(approve=False), opportunity()
    url = f"/opportunities/{found['id']}/rescore"
    assert post(url, {"scoringConfigId": draft["id"]}).status_code == 409  # nobody approved it
    assert post(url, {"scoringConfigId": str(uuid.uuid4())}).status_code == 404
    assert post(url, {"scoringConfigId": FIRST}, "VIEWER").status_code == 403


# --- Notices ---------------------------------------------------------------------------------------


def test_a_finished_run_gives_its_owner_one_notice(start, make_worker, get, post, client, sign_in):
    post("/notifications/read", {}, "SALES")
    assert get("/notifications/unread")["unread"] == 0
    _campaign, run, _headers = start()
    make_worker().run_next()
    mine = [n for n in get("/notifications?limit=100")["items"] if n["targetId"] == run]
    assert len(mine) == 1
    assert mine[0]["kind"] == "RUN_FINISHED" and "Cloud work" in mine[0]["message"] and not mine[0]["read"]
    # Only this person sees it, and only this person can mark it.
    admin = client.get("/api/v1/notifications?limit=100", headers=sign_in("ADMIN")).get_json()["items"]
    assert run not in [n["targetId"] for n in admin]
    post("/notifications/read", {"ids": [mine[0]["id"]]}, "ADMIN")
    assert get("/notifications/unread")["unread"] >= 1
    assert post("/notifications/read", {"ids": [mine[0]["id"]]}).get_json()["unread"] == 0


def test_approval_tells_the_admin_and_then_the_writer(post, get, finish, opportunity, client, sign_in):
    found = opportunity()
    ask = {"channel": "EMAIL_DRAFT", "recipientRole": "Head of Cloud Platforms"}
    draft = finish(post(f"/opportunities/{found['id']}/outreach", ask))["result"]["id"]
    exact = {"revisionHash": get(f"/outreach-drafts/{draft}")["revisionHash"]}
    approval = post(f"/outreach-drafts/{draft}/request-approval", exact).get_json()
    post(f"/outreach-drafts/{draft}/request-approval", exact)

    def kinds(role):
        items = client.get("/api/v1/notifications?limit=100", headers=sign_in(role)).get_json()["items"]
        return [n["kind"] for n in items if n["targetId"] == draft]

    assert kinds("ADMIN") == ["APPROVAL_NEEDED"]
    post(f"/approvals/{approval['id']}/reject", exact | {"reason": "Too long"}, "ADMIN")
    assert kinds("SALES") == ["APPROVAL_DECIDED"]
