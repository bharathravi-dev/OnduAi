"""The routes that only the dashboard uses."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import tables as t
from app.seed import fixed_id

PROFILE = {
    "industries": ["Banking"],
    "geographies": ["India"],
    "minEmployees": 100,
    "maxEmployees": 5000,
    "technologies": [],
    "businessChallenges": ["Old systems"],
    "buyingSignalTypes": ["FUNDING"],
    "exclusions": [],
}


@pytest.fixture
def other(app):
    token = app.extensions["onduai"].tokens.issue_fixture_token("other|admin")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def lead(owner_engine):
    """A campaign with one company, one lead, one stale signal, a cited fact and a scored opportunity."""
    ids = {n: uuid.uuid4() for n in ("campaign", "run", "company", "claim", "signal", "opportunity", "score", "source")}
    org, word = fixed_id("org"), uuid.uuid4().hex[:10]
    with Session(owner_engine) as s, s.begin():
        service = s.scalars(select(t.Capability).where(t.Capability.organisation_id == org)).first()

        def add(table, **values):
            s.add(table(organisation_id=org, **values))
            s.flush()

        add(
            t.Campaign,
            id=ids["campaign"],
            name=word,
            objective="x",
            icp_id=fixed_id("icp:1"),
            capability_version_id=fixed_id("capabilities:1"),
            scoring_config_id=fixed_id("scoring:1"),
            created_by=fixed_id("user:admin"),
            status="ACTIVE",
            limits={"maxCompanies": 5},
        )
        add(
            t.AgentExecution,
            id=ids["run"],
            campaign_id=ids["campaign"],
            requested_by=fixed_id("user:admin"),
            status="COMPLETED",
            snapshot={},
            idempotency_key=word,
            request_hash="x",
            budget={},
            mode="FIXTURE",
        )
        add(
            t.Company,
            id=ids["company"],
            legal_name=f"100%_{word}",
            canonical_domain=f"{word}.invalid",
            industry="Banking",
            identity_status="VERIFIED",
        )
        add(
            t.Lead,
            campaign_id=ids["campaign"],
            company_id=ids["company"],
            status="NEEDS_RESEARCH",
            discovery_reason="Found in a list",
        )
        add(
            t.Claim,
            id=ids["claim"],
            execution_id=ids["run"],
            company_id=ids["company"],
            text="It raised money",
            claim_kind="FACT",
            verification_status="VERIFIED",
        )
        add(
            t.BuyingSignal,
            id=ids["signal"],
            company_id=ids["company"],
            claim_id=ids["claim"],
            type="FUNDING",
            title="Raised money",
            event_key=word,
            description="d",
            status="STALE",
        )
        add(
            t.Opportunity,
            id=ids["opportunity"],
            company_id=ids["company"],
            signal_id=ids["signal"],
            service_id=service.id,
            rationale="r",
            assumptions=[],
        )
        add(
            t.OpportunityScore,
            id=ids["score"],
            opportunity_id=ids["opportunity"],
            scoring_config_id=fixed_id("scoring:1"),
            execution_id=ids["run"],
            factors={"factors": [], "weights": {}, "proposedSolution": "p", "recommendedAction": "a"},
            score=50,
            coverage=1,
            gate_passed=False,
            tier="NEEDS_RESEARCH",
            explanation="e",
        )
        s.get_one(t.Opportunity, ids["opportunity"]).current_score_id = ids["score"]
        add(t.OpportunityCampaign, opportunity_id=ids["opportunity"], campaign_id=ids["campaign"])
    return ids | {"word": word}


def test_profile_is_drafted_once_versioned_and_approved_by_sales(client, sign_in, owner_engine):
    sales, name = sign_in("SALES"), uuid.uuid4().hex
    key = {"Idempotency-Key": uuid.uuid4().hex}
    body = {"name": name, "profile": PROFILE}
    assert client.post("/api/v1/customer-profiles", json=body, headers=sign_in("VIEWER") | key).status_code == 403
    first = client.post("/api/v1/customer-profiles", json=body, headers=sales | key)
    assert first.status_code == 201, first.get_json()
    again = client.post("/api/v1/customer-profiles", json=body, headers=sales | key).get_json()
    assert again == first.get_json()
    assert (again["version"], again["status"], again["profile"]) == (1, "DRAFT", PROFILE)
    changed = {"name": name, "profile": PROFILE | {"industries": ["Retail"]}}
    assert client.post("/api/v1/customer-profiles", json=changed, headers=sales | key).status_code == 409
    second = client.post(
        "/api/v1/customer-profiles", json=changed, headers=sales | {"Idempotency-Key": uuid.uuid4().hex}
    ).get_json()
    assert second["version"] == 2

    url = f"/api/v1/customer-profiles/{again['id']}/approve"
    stale = client.post(url, json={"version": 9, "reason": "ok"}, headers=sales)
    assert (stale.status_code, stale.get_json()["error"]["code"]) == (409, "STALE_VERSION")
    for _ in range(2):  # a double click approves once
        done = client.post(url, json={"version": 1, "reason": "ok"}, headers=sales)
        assert (done.status_code, done.get_json()["status"]) == (200, "APPROVED")
    with Session(owner_engine) as s:
        count = select(func.count()).select_from(t.AuditLog).where(t.AuditLog.entity_id == uuid.UUID(again["id"]))
        assert s.scalar(count) == 1


def test_profile_sizes_must_be_in_order(client, sign_in):
    body = {"name": "x", "profile": PROFILE | {"minEmployees": 10, "maxEmployees": 5}}
    headers = sign_in("SALES") | {"Idempotency-Key": uuid.uuid4().hex}
    assert client.post("/api/v1/customer-profiles", json=body, headers=headers).status_code == 422


def test_service_list_approval_is_for_admins_and_needs_services(client, sign_in, owner_engine):
    empty = uuid.uuid4()
    with Session(owner_engine) as s, s.begin():
        s.add(t.CapabilityVersion(id=empty, organisation_id=fixed_id("org"), version_no=99, status="DRAFT"))
    url, body = f"/api/v1/capability-versions/{empty}/approve", {"version": 99, "reason": "ok"}
    assert client.post(url, json=body, headers=sign_in("SALES")).status_code == 403
    assert client.post(url, json=body, headers=sign_in("ADMIN")).status_code == 409
    with Session(owner_engine) as s, s.begin():
        s.add(
            t.Capability(
                organisation_id=fixed_id("org"),
                capability_version_id=empty,
                service_key="fixture",
                name="Fixture service",
                description="Fictional",
            )
        )
    done = client.post(url, json=body, headers=sign_in("ADMIN"))
    assert (done.status_code, done.get_json()["status"]) == (200, "APPROVED")


def test_settings_are_for_admins_and_hold_no_secret(client, sign_in):
    assert client.get("/api/v1/settings", headers=sign_in("SALES")).status_code == 403
    reply = client.get("/api/v1/settings", headers=sign_in("ADMIN"))
    assert reply.get_json()["dataMode"] == "fixture"
    assert "t" * 40 not in reply.get_data(as_text=True)
    assert not any(word in key.lower() for key in reply.get_json() for word in ("key", "secret", "url", "password"))


def test_leads_filter_search_and_explain(client, sign_in, lead):
    viewer = sign_in("VIEWER")

    def found(query):
        return client.get(f"/api/v1/leads?campaignId={lead['campaign']}&{query}", headers=viewer).get_json()["items"]

    [row] = found("status=NEEDS_RESEARCH&industry=banking")
    assert row["statusReason"] == "The event it was found for is too old"
    assert found("status=QUALIFIED") == []
    assert len(found(f"search=100%25_{lead['word']}")) == 1
    assert found("search=1%25_") == []  # % and _ are plain characters in a search


def test_company_signals_and_counts(client, sign_in, lead):
    viewer = sign_in("VIEWER")
    company = client.get(f"/api/v1/companies/{lead['company']}", headers=viewer).get_json()
    assert [c["text"] for c in company["claims"]] == ["It raised money"]
    assert [s["verificationStatus"] for s in company["signals"]] == ["STALE"]
    url = f"/api/v1/signals?companyId={lead['company']}&type=FUNDING&verificationStatus="
    assert client.get(url + "STALE", headers=viewer).get_json()["total"] == 1
    assert client.get(url + "VERIFIED", headers=viewer).get_json()["total"] == 0
    counts = client.get(f"/api/v1/analytics?campaignId={lead['campaign']}", headers=viewer).get_json()
    assert counts == {
        "campaigns": 1,
        "leads": {"NEEDS_RESEARCH": 1},
        "signals": {"STALE": 1},
        "opportunities": {"NEEDS_RESEARCH": 1},
        "conversations": {},
        "meetingsBooked": 0,
    }
    runs = client.get(f"/api/v1/executions?campaignId={lead['campaign']}", headers=viewer).get_json()
    assert [r["id"] for r in runs["items"]] == [str(lead["run"])]


def test_a_run_names_the_company_of_each_step(client, sign_in, lead, owner_engine):
    with Session(owner_engine) as s, s.begin():
        s.get_one(t.AgentExecution, lead["run"]).budget = {"maxToolCalls": 1, "maxTokens": 0, "maxCostUsd": 0}
        for branch in ("", f"{lead['company']}:signal"):
            s.add(
                t.AgentTask(
                    organisation_id=fixed_id("org"),
                    execution_id=lead["run"],
                    agent_code="AG-005",
                    branch_key=branch,
                    status="COMPLETED",
                    input={},
                )
            )
    run = client.get(f"/api/v1/executions/{lead['run']}", headers=sign_in("VIEWER")).get_json()
    assert {k["branch"]: k["company"] for k in run["tasks"]} == {
        "": None,
        f"{lead['company']}:signal": f"100%_{lead['word']}",
    }


def test_review_needs_the_current_version_and_a_sales_role(client, sign_in, lead):
    url, sales = f"/api/v1/opportunities/{lead['opportunity']}", sign_in("SALES")
    body = {"status": "REVIEWED", "expectedVersion": 1}
    assert client.patch(url, json=body, headers=sign_in("VIEWER")).status_code == 403
    done = client.patch(url, json=body, headers=sales).get_json()
    assert (done["status"], done["version"]) == ("REVIEWED", 2)
    late = client.patch(url, json=body | {"status": "ARCHIVED"}, headers=sales)
    assert (late.status_code, late.get_json()["error"]["code"]) == (409, "STALE_VERSION")
    listed = f"/api/v1/opportunities?campaignId={lead['campaign']}&status="
    assert client.get(listed + "REVIEWED", headers=sales).get_json()["total"] == 1
    assert client.get(listed + "NEW", headers=sales).get_json()["total"] == 0


def test_feedback_belongs_to_the_score_it_judges(client, sign_in, lead):
    body = {"opportunityId": str(lead["opportunity"]), "outcome": "RELEVANT", "scoreVersionId": str(lead["score"])}
    assert client.post("/api/v1/feedback", json=body, headers=sign_in("SALES")).status_code == 201
    wrong = body | {"scoreVersionId": str(uuid.uuid4())}
    assert client.post("/api/v1/feedback", json=wrong, headers=sign_in("SALES")).status_code == 404


def test_sorting_by_score_pages_without_gaps_or_repeats(client, sign_in, lead):
    viewer, seen, cursor = sign_in("VIEWER"), [], ""
    while cursor is not None:
        url = "/api/v1/opportunities?sort=score&limit=1" + (f"&cursor={cursor}" if cursor else "")
        page = client.get(url, headers=viewer).get_json()
        seen += page["items"]
        cursor = page["nextCursor"]
    scores = [i["score"]["value"] for i in seen]
    assert scores == sorted(scores, reverse=True)
    assert len({i["id"] for i in seen}) == page["total"] >= 1


def test_another_organisation_sees_none_of_it(client, other, lead):
    for url in (
        f"campaigns/{lead['campaign']}",
        f"companies/{lead['company']}",
        f"opportunities/{lead['opportunity']}",
        f"executions/{lead['run']}",
    ):
        assert client.get(f"/api/v1/{url}", headers=other).status_code == 404, url
    for url in ("leads", "signals", "executions", "customer-profiles", "opportunities"):
        assert client.get(f"/api/v1/{url}", headers=other).get_json()["total"] == 0, url
    counts = client.get("/api/v1/analytics", headers=other).get_json()
    assert not any(counts.values())
    change = {"status": "REVIEWED", "expectedVersion": 1}
    assert client.patch(f"/api/v1/opportunities/{lead['opportunity']}", json=change, headers=other).status_code == 404
