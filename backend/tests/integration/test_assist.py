"""Runs with one agent: service and profile drafts, outreach with approval, watching, feedback, optional agents."""

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from google.adk.models import LlmResponse
from google.genai import types
from sqlalchemy import func, select, update

from app.agents.canned import CannedModel, _agent_code
from app.db import tenant_session
from app.knowledge.index import KnowledgeIndex
from app.models import tables as t
from app.seed import fixed_id
from app.services.watching import next_time

ORG = fixed_id("org")
SERVICES = """# Fictional cloud engineering
Moves shops to containers, step by step.

Industries: Retail technology, Logistics
Technologies: Kubernetes, AWS
Problems solved: Slow releases

# Fictional test automation
Checks every change of a business application before it goes live.

Industries: Banking
Technologies: Python
Problems solved: Late defects, Slow releases

# Office
The office is open from nine to five.
"""


class Answers(CannedModel):
    """The canned model, but one agent always gives this answer after reading its sources."""

    agent: str
    change: object

    async def generate_content_async(self, llm_request, stream=False):
        async for reply in super().generate_content_async(llm_request, stream):
            text = reply.content.parts[0].text
            if text and _agent_code(llm_request) == self.agent:
                out = json.loads(text)
                self.change(out)
                reply = LlmResponse(content=types.Content(role="model", parts=[types.Part(text=json.dumps(out))]))
            yield reply


@pytest.fixture
def document(client, sign_in, engine, settings, embedder):
    index, made_ids = KnowledgeIndex(engine, settings, embedder), []

    def add(text=SERVICES, approve=True):
        headers = sign_in("ADMIN")
        text += f"\n# Reference\n{uuid.uuid4().hex}\n"
        form = {"file": (io.BytesIO(text.encode()), "services.md"), "title": "Fictional services"}
        made = client.post("/api/v1/knowledge/documents", data=form, headers=headers).get_json()
        if approve:
            url = f"/api/v1/knowledge/documents/{made['id']}/approve"
            assert client.post(url, json={"version": 1, "reason": "Checked"}, headers=headers).status_code == 200
            while index.run_next():
                pass
        made_ids.append((made["id"], 2 if approve else 1))
        return made["id"]

    yield add
    for document_id, version in made_ids:  # other tests search the same index
        url = f"/api/v1/knowledge/documents/{document_id}/withdraw"
        reply = client.post(url, json={"version": version, "reason": "Test over"}, headers=sign_in("ADMIN"))
        assert reply.status_code == 200, reply.get_json()


# --- Services from documents ---------------------------------------------------------------------


def test_services_are_drafted_from_chosen_documents_corrected_and_approved(post, get, finish, document):
    other = document("# Fictional secret service\nNobody chose this.\n\nTechnologies: Cobol\n")
    chosen = document()
    state = finish(post("/capability-versions/draft", {"documentIds": [chosen]}, "ADMIN"))
    assert state["status"] == "COMPLETED", state
    assert state["kind"] == "DRAFT_SERVICES"
    assert any("Office" in note for note in state["result"]["notes"])

    draft = next(v for v in get("/capability-versions")["items"] if v["id"] == state["result"]["id"])
    assert draft["status"] == "DRAFT"
    services = {s["name"]: s for s in draft["services"]}
    assert set(services) == {"Fictional cloud engineering", "Fictional test automation"}  # nothing from `other`
    cloud = services["Fictional cloud engineering"]
    assert cloud["technologies"] == ["Kubernetes", "AWS"]
    assert "containers" in cloud["sources"][0]["excerpt"]
    assert other not in str(draft)

    # Before approval no campaign can use it, and an admin can correct it.
    base = f"/capability-versions/{draft['id']}"
    change = {k: cloud[k] for k in ("industries", "technologies", "problems")}
    change |= {"name": cloud["name"], "description": "Moves shops to containers."}
    assert post(f"{base}/services/{cloud['id']}", change, "SALES", method="patch").status_code == 403
    assert post(f"{base}/services/{cloud['id']}", change, "ADMIN", method="patch").status_code == 204
    clash = change | {"name": "fictional TEST automation"}
    assert post(f"{base}/services/{cloud['id']}", clash, "ADMIN", method="patch").status_code == 409
    last = services["Fictional test automation"]["id"]
    assert post(f"{base}/services/{last}", role="ADMIN", method="delete").status_code == 204
    approval = {"version": draft["version"], "reason": "Checked"}
    approved = post(f"{base}/approve", approval, "ADMIN").get_json()
    assert [s["description"] for s in approved["services"]] == ["Moves shops to containers."]
    assert post(f"{base}/services/{cloud['id']}", change, "ADMIN", method="patch").status_code == 409


def test_a_service_keeps_its_key_across_lists(post, finish, document, engine):
    state = finish(post("/capability-versions/draft", {"documentIds": [document()]}, "ADMIN"))
    with tenant_session(engine, ORG) as session:
        keys = dict(
            session.execute(
                select(t.Capability.name, t.Capability.service_key).where(
                    t.Capability.capability_version_id == uuid.UUID(state["result"]["id"])
                )
            ).all()
        )
    assert keys["Fictional cloud engineering"] == "cloud-engineering"  # the key of the first list


def test_only_approved_documents_and_only_admins(post, document):
    chosen = document()
    assert post("/capability-versions/draft", {"documentIds": [chosen]}, "SALES").status_code == 403
    waiting = document(approve=False)
    assert post("/capability-versions/draft", {"documentIds": [chosen, waiting]}, "ADMIN").status_code == 409
    unknown = str(uuid.uuid4())
    assert post("/capability-versions/draft", {"documentIds": [unknown]}, "ADMIN").status_code == 409


def test_a_service_without_a_source_is_not_saved(post, finish, document, engine):
    def invent(out):
        out["capabilities"][0]["evidenceIds"] = []

    chosen = document()
    with tenant_session(engine, ORG) as session:
        before = session.scalar(select(func.count()).select_from(t.CapabilityVersion))
    model = Answers(model="fixture", agent="AG-002", change=invent)
    state = finish(post("/capability-versions/draft", {"documentIds": [chosen]}, "ADMIN"), model)
    assert state["status"] == "FAILED"
    with tenant_session(engine, ORG) as session:
        assert session.scalar(select(func.count()).select_from(t.CapabilityVersion)) == before


def test_a_request_made_twice_starts_one_run(post, document):
    body, key = {"documentIds": [document()]}, uuid.uuid4().hex
    first = post("/capability-versions/draft", body, "ADMIN", key)
    assert post("/capability-versions/draft", body, "ADMIN", key).get_json() == first.get_json()
    other = {"documentIds": [document()]}
    assert post("/capability-versions/draft", other, "ADMIN", key).status_code == 409


# --- Customer profile ----------------------------------------------------------------------------


def test_a_customer_profile_is_drafted_from_a_goal(post, get, finish):
    body = {
        "name": f"Banks {uuid.uuid4().hex[:6]}",
        "objective": "Find banks with more than 1,000 employees that need application modernisation",
        "capabilityVersionId": str(fixed_id("capabilities:1")),
        "exclusions": ["Gaming"],
    }
    state = finish(post("/customer-profiles/draft", body))
    assert state["status"] == "COMPLETED", state
    assert "Which countries should the companies be in?" in state["result"]["notes"]
    made = next(p for p in get("/customer-profiles?limit=100")["items"] if p["id"] == state["result"]["id"])
    assert (made["name"], made["status"], made["version"]) == (body["name"], "DRAFT", 1)
    assert "Banking" in made["profile"]["industries"]
    assert made["profile"]["minEmployees"] == 1000
    assert made["profile"]["exclusions"] == ["Gaming"]


# --- Optional agents in a campaign -----------------------------------------------------------------


def test_contacts_and_vendors_are_added_when_chosen(get, opportunity):
    plain = opportunity(limit=5)
    before = get(f"/opportunities/{plain['id']}")
    rich = opportunity(limit=5, optional=("AG-007", "AG-010"))
    after = get(f"/opportunities/{rich['id']}")
    [person] = after["contacts"]
    assert (person["name"], person["status"]) == ("Asha Example", "VERIFIED")
    factors = {f["factor"]: f["value"] for f in after["score"]["factors"]}
    assert factors["CONTACT_ACCESS"] == 75
    if {f["factor"]: f["value"] for f in before["score"]["factors"]}["CONTACT_ACCESS"] is None:
        assert after["score"]["value"] > before["score"]["value"]

    bank = next(
        o
        for o in get(f"/opportunities?campaignId={rich['campaign']}&limit=100")["items"]
        if o["company"]["name"] == "Placeholder Bank"
    )
    detail = get(f"/opportunities/{bank['id']}")
    # The bank's page is from 2024, so the person may have left. Only the role is kept.
    assert [(c["name"], c["designation"], c["sourceUrl"]) for c in detail["contacts"]] == [
        (None, "Head of Applications", None)
    ]
    assert {f["factor"]: f["value"] for f in detail["score"]["factors"]}["CONTACT_ACCESS"] == 50
    assert "Ravi" not in str(detail)  # not through the text of the page either
    assert [(v["name"], v["relationship"]) for v in detail["vendors"]] == [("Invented Hosting Services", "DOCUMENTED")]
    assert {"AG-007", "AG-010"} <= {k["agentId"] for k in get(f"/executions/{rich['run']}")["tasks"]}


def test_a_failed_optional_agent_does_not_stop_the_scores(start, make_worker, get):
    def guess(out):
        for person in out["contacts"]:
            person["name"] = "Someone Invented"

    campaign, run, _headers = start(optional=("AG-007",))
    assert make_worker(Answers(model="fixture", agent="AG-007", change=guess)).run_next()
    state = get(f"/executions/{run}")
    assert state["status"] == "PARTIAL"
    assert get(f"/opportunities?campaignId={campaign}")["total"] > 0
    assert "Someone Invented" not in str(state)


# --- Outreach --------------------------------------------------------------------------------------


@pytest.fixture
def draft(post, get, finish, opportunity):
    def make(**options):
        found = opportunity()
        body = {"channel": "EMAIL_DRAFT", "recipientRole": "Head of Cloud Platforms"} | options
        state = finish(post(f"/opportunities/{found['id']}/outreach", body))
        assert state["status"] == "COMPLETED", state
        return get(f"/outreach-drafts/{state['result']['id']}")

    return make


def test_a_draft_is_approved_and_exported_once(draft, post, get, make_worker, engine):
    made = draft()
    assert made["status"] == "DRAFT"
    assert made["evidence"] and all(c["passed"] for c in made["checks"])
    url, exact = f"/outreach-drafts/{made['id']}", {"revisionHash": made["revisionHash"]}
    assert post(f"{url}/export", exact).status_code == 403  # TC-012: nobody approved it
    approval = post(f"{url}/request-approval", exact).get_json()
    assert post(f"{url}/request-approval", exact).get_json()["id"] == approval["id"]
    assert made["id"] in [i["draftId"] for i in get("/approvals")["items"]]
    assert post(f"{url}/export", exact).status_code == 403

    decide = f"/approvals/{approval['id']}/approve"
    assert post(decide, exact | {"reason": "Fine"}, "SALES").status_code == 403
    assert post(decide, {"revisionHash": "0" * 64, "reason": "Fine"}, "ADMIN").status_code == 409
    assert post(decide, exact | {"reason": "Fine"}, "ADMIN").get_json()["status"] == "APPROVED"
    text = post(f"{url}/export", exact).get_json()
    assert text == {"subject": made["subject"], "body": made["body"]}
    assert post(f"{url}/export", exact).status_code == 403  # one approval, one export

    while make_worker().run_next():
        pass
    with tenant_session(engine, ORG) as session:
        advice = session.scalars(
            select(t.AgentTask.output)
            .join(t.AgentExecution, t.AgentExecution.id == t.AgentTask.execution_id)
            .where(t.AgentExecution.idempotency_key == f"REVIEW_DRAFT:{approval['id']}")
        ).one()
    assert advice["recommendation"] == "ALLOW"


def test_an_edit_ends_the_approval(draft, post, get):
    made = draft()
    url, exact = f"/outreach-drafts/{made['id']}", {"revisionHash": made["revisionHash"]}
    approval = post(f"{url}/request-approval", exact).get_json()
    post(f"/approvals/{approval['id']}/approve", exact | {"reason": "Fine"}, "ADMIN")
    edit = {"subject": "A shorter question", "body": "Hello, may we talk?", "expectedRevision": made["revision"]}
    new = post(url, edit, method="patch").get_json()
    assert (new["revision"], new["status"], new["approval"]) == (made["revision"] + 1, "DRAFT", None)
    assert post(url, edit, method="patch").status_code == 409  # someone else was faster
    assert post(f"{url}/export", exact).status_code == 409
    assert post(f"/outreach-drafts/{new['id']}/export", {"revisionHash": new["revisionHash"]}).status_code == 403
    old = get(url)
    assert (old["status"], old["approval"]["status"], old["newestId"]) == ("EXPIRED", "EXPIRED", new["id"])


@pytest.mark.parametrize(
    ("body", "rule"),
    [("Call me on +91 98765 43210", "P3"), ("Write to asha@example.com", "P3"), ("We guarantee success", "P6")],
)
def test_text_that_breaks_a_rule_cannot_be_approved(draft, post, body, rule):
    made = draft()
    edit = {"subject": "Hello", "body": body, "expectedRevision": made["revision"]}
    new = post(f"/outreach-drafts/{made['id']}", edit, method="patch").get_json()
    assert [c["rule"] for c in new["checks"] if not c["passed"]] == [rule]
    asked = post(f"/outreach-drafts/{new['id']}/request-approval", {"revisionHash": new["revisionHash"]})
    assert asked.status_code == 409 and rule in asked.get_data(as_text=True)


def test_rules_are_checked_again_at_export(draft, post, get, engine):
    made = draft()
    exact, url = {"revisionHash": made["revisionHash"]}, f"/outreach-drafts/{made['id']}"

    def approved():
        approval = post(f"{url}/request-approval", exact).get_json()
        post(f"/approvals/{approval['id']}/approve", exact | {"reason": "Fine"}, "ADMIN")
        return uuid.UUID(approval["id"])

    approval_id = approved()
    company = get(f"/opportunities/{made['opportunityId']}")["company"]["id"]
    block = f"/companies/{company}/no-contact"
    assert post(block, {"active": True, "reason": "They asked us"}, method="put").status_code == 204
    try:
        assert not get(f"/companies/{company}")["mayContact"]
        assert "P4" in post(f"{url}/export", exact).get_data(as_text=True)
        refused = post(f"/opportunities/{made['opportunityId']}/outreach", {"recipientRole": "Head"})
        assert refused.status_code == 409
    finally:
        assert post(block, {"active": False, "reason": "They agreed"}, method="put").status_code == 204
    with tenant_session(engine, ORG) as session:
        session.execute(
            update(t.Approval)
            .where(t.Approval.id == approval_id)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    late = post(f"{url}/export", exact)
    assert late.status_code == 403 and "ended" in late.get_data(as_text=True)
    approved()  # an ended approval can be asked for again
    assert post(f"{url}/export", exact).status_code == 200


def test_the_agent_may_not_invent_a_private_address(post, finish, opportunity):
    def private(out):
        out["body"] += "\nI will write to asha.example@example-retail.com"

    found = opportunity()
    asked = post(f"/opportunities/{found['id']}/outreach", {"recipientRole": "Head of Cloud Platforms"})
    assert finish(asked, Answers(model="fixture", agent="AG-012", change=private))["status"] == "FAILED"


def test_advice_cannot_allow_what_the_server_refused(engine):
    from app.orchestration.assist import AssistRun

    run = AssistRun.__new__(AssistRun)
    run._data = {"findings": [{"rule": "P3", "passed": False, "detail": "x"}], "draft": {}}
    check = run._review({}).check
    out = {"recommendation": "ALLOW", "policyReferences": ["P3", "P99"], "reasons": ["Fine"]}
    problems = " ".join(check(out))
    assert "ALLOW is not possible" in problems and "P99" in problems


# --- Watching --------------------------------------------------------------------------------------


def test_a_watched_company_shows_each_event_once(post, get, finish, opportunity, engine):
    """TC-013. The retailer's events are known from the campaign; the logistics firm has none in the period."""
    found = opportunity()
    company = found["company"]["id"]

    def events():
        with tenant_session(engine, ORG) as session:
            return session.scalar(
                select(func.count()).select_from(t.BuyingSignal).where(t.BuyingSignal.company_id == uuid.UUID(company))
            )

    before = events()
    watch = post("/watchlists", {"companyId": company, "timezone": "Asia/Kolkata"}).get_json()
    again = post("/watchlists", {"companyId": company, "timezone": "Asia/Kolkata"}).get_json()
    assert again["id"] == watch["id"]
    state = finish(post(f"/watchlists/{watch['id']}/check"))
    assert state["status"] == "COMPLETED", state
    assert state["result"]["notes"]  # it saw the events
    assert events() == before  # and knew them all
    finish(post(f"/watchlists/{watch['id']}/check"))
    assert events() == before

    shown = next(w for w in get("/watchlists")["items"] if w["id"] == watch["id"])
    assert shown["lastSuccessAt"] and shown["found"] == []
    assert datetime.fromisoformat(shown["nextRunAt"]) > datetime.now(UTC) + timedelta(hours=22)
    with tenant_session(engine, ORG) as session:
        waiting = session.scalar(
            select(func.count())
            .select_from(t.AgentExecution)
            .where(
                t.AgentExecution.status == "QUEUED",
                t.AgentExecution.snapshot["input"]["watchlistId"].astext == watch["id"],
            )
        )
    assert waiting == 1  # never more than one check in the queue
    paused = post(f"/watchlists/{watch['id']}", {"active": False}, method="patch").get_json()
    assert paused["nextRunAt"] is None
    assert post(f"/watchlists/{watch['id']}/check").status_code == 409


def test_a_new_event_is_saved_checked_and_found_only_once(post, get, finish, engine):
    """A company that no campaign has studied: the first check finds its events, the second finds nothing new."""
    with tenant_session(engine, ORG) as session:
        firm = session.scalars(select(t.Company).where(t.Company.canonical_domain == "watched-retail.invalid")).first()
        assert firm is None
        retail = session.scalars(
            select(t.Company).where(t.Company.canonical_domain == "example-retail.invalid")
        ).first()
        signals = select(t.BuyingSignal.id).where(t.BuyingSignal.company_id == retail.id) if retail else None
        if signals is not None:  # look like a first visit: the known events get another company's sources
            links = session.scalars(select(t.BuyingSignal.claim_id).where(t.BuyingSignal.company_id == retail.id)).all()
            session.execute(t.ClaimEvidence.__table__.delete().where(t.ClaimEvidence.claim_id.in_(links)))
            session.execute(
                update(t.BuyingSignal)
                .where(t.BuyingSignal.company_id == retail.id)
                .values(event_key=func.concat("old:", t.BuyingSignal.id))
            )
        company = str(retail.id)
    watch = post("/watchlists", {"companyId": company, "timezone": "Asia/Kolkata", "cadence": "WEEKLY"}).get_json()
    with tenant_session(engine, ORG) as session:  # as if this were the first check
        session.execute(
            update(t.Watchlist).where(t.Watchlist.id == uuid.UUID(watch["id"])).values(last_success_at=None)
        )
    finish(post(f"/watchlists/{watch['id']}/check"))
    first = next(w for w in get("/watchlists")["items"] if w["id"] == watch["id"])["found"]
    assert {e["title"] for e in first} >= {"Example Retail expands its digital commerce platform"}
    assert {e["verificationStatus"] for e in first} == {"VERIFIED"}

    def notices():
        items = get("/notifications?limit=100")["items"]
        return sorted(n["message"] for n in items if n["kind"] == "WATCH_EVENT" and n["targetId"] == company)

    told = notices()
    assert len(told) == len(first)  # TC-013: one notice for each event, also after the next check
    finish(post(f"/watchlists/{watch['id']}/check"))
    assert next(w for w in get("/watchlists")["items"] if w["id"] == watch["id"])["found"] == first
    assert notices() == told


def test_the_next_check_keeps_its_time_of_day_when_the_clocks_change():
    evening = datetime(2026, 3, 28, 19, 0, tzinfo=UTC)  # 20:00 in Berlin; summer time starts that night
    assert next_time("DAILY", "Europe/Berlin", evening) == datetime(2026, 3, 29, 18, 0, tzinfo=UTC)
    assert next_time("WEEKLY", "Asia/Kolkata", evening) == evening + timedelta(days=7)


def test_an_unknown_time_zone_is_refused(post):
    assert post("/watchlists", {"companyId": str(uuid.uuid4()), "timezone": "Mars/Base"}).status_code == 422


# --- Feedback --------------------------------------------------------------------------------------


def test_too_little_feedback_changes_nothing(post, get, finish, opportunity, engine):
    """TC-014."""
    found = opportunity()
    body = {"opportunityId": found["id"], "outcome": "NOT_RELEVANT", "scoreVersionId": found["score"]["id"]}
    assert post("/feedback", body).status_code == 201

    def settings():
        with tenant_session(engine, ORG) as session:
            configs = session.execute(select(t.ScoringConfig.id, t.ScoringConfig.weights)).all()
            profiles = session.execute(select(t.CustomerProfile.id, t.CustomerProfile.profile)).all()
            return str(sorted(configs, key=str)), str(sorted(profiles, key=str))

    before = settings()
    state = finish(post(f"/campaigns/{found['campaign']}/learn"))
    assert state["status"] == "COMPLETED", state
    assert any("At least 20" in n for n in state["result"]["notes"])
    assert not any(n.startswith("Suggestion") for n in state["result"]["notes"])

    for _ in range(20):
        assert post("/feedback", body).status_code == 201
    state = finish(post(f"/campaigns/{found['campaign']}/learn"))
    assert any(n.startswith("Suggestion") for n in state["result"]["notes"])
    assert settings() == before  # suggestions are only shown


# --- Reading ---------------------------------------------------------------------------------------


def test_dates_filter_signals_and_the_overview(get, opportunity):
    opportunity()
    late = get("/signals?dateFrom=2026-12-16&limit=100")["items"]
    assert late and all(s["eventDate"] >= "2026-12-16" for s in late)
    assert get("/signals?dateTo=2020-01-01")["total"] == 0
    today = datetime.now(UTC).date()
    assert get(f"/analytics?from={today}&to={today}")["opportunities"]
    assert get(f"/analytics?to={today - timedelta(days=1)}")["opportunities"] == {}


def test_an_opportunity_is_flagged_when_a_source_is_withdrawn(get, opportunity, engine):
    """TC-022, the part about matches that were already made."""
    found = opportunity()
    assert found["needsRecheck"] is False
    source = uuid.UUID(get(f"/opportunities/{found['id']}")["evidenceIds"][0])

    def permit(value):
        with tenant_session(engine, ORG) as session:
            session.execute(update(t.Evidence).where(t.Evidence.id == source).values(permission_status=value))

    permit("REVOKED")
    try:
        detail = get(f"/opportunities/{found['id']}")
        assert detail["needsRecheck"] is True
        assert str(source) not in detail["evidenceIds"]
    finally:
        permit("ALLOWED")
