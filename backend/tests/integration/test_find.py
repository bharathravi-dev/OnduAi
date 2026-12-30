"""Step 1, Find: from a business domain to a list of companies, then to checked leads."""

import uuid

import pytest
from sqlalchemy import select

from app.db import tenant_session
from app.models import tables as t
from app.seed import fixed_id

ORG = fixed_id("org")
APPROVED = {"icpId": str(fixed_id("icp:1")), "capabilityVersionId": str(fixed_id("capabilities:1"))}


@pytest.fixture
def search(post, get, finish):
    def search(**body):
        reply = post("/lead-searches", {"businessDomain": "Retail technology", "place": "India"} | body)
        state = finish(reply)
        return state, get(f"/lead-searches/{state['id']}")

    return search


def test_a_business_domain_gives_companies_with_their_pages(search, get):
    state, found = search(need="cloud")
    assert state["kind"] == "FIND" and state["status"] == "COMPLETED"
    assert state["result"]["id"] == found["id"]
    assert [c["name"] for c in found["companies"]] == ["Example Retail Technologies"]
    company = found["companies"][0]
    assert company["url"] == "https://example-retail.invalid/about" and company["mayContact"]
    assert "NEWS" in {p["kind"] for p in company["pages"]}
    assert len(found["searches"]) == 4
    assert all("Retail technology" in s["text"] for s in found["searches"][1:])
    # A company of another domain is never offered, although its page came up in the search.
    assert not any("mock-gaming" in c["domain"] for c in found["companies"])
    assert get("/lead-searches")["items"][0]["businessDomain"] == "Retail technology"


def test_place_decides_and_nothing_found_is_said(search):
    assert search(businessDomain="Banking", place="Singapore")[1]["companies"][0]["name"] == "Placeholder Bank"
    state, none = search(businessDomain="Shipbuilding", place="Norway")
    assert state["status"] == "COMPLETED" and none["companies"] == []


def test_only_the_chosen_companies_are_checked(search, post, get, finish):
    _state, found = search(businessDomain="Banking", place="Singapore", need="application work")
    url = f"/lead-searches/{found['id']}/check"
    reply = post(url, {"domains": ["placeholder-bank.invalid"], **APPROVED}, key="check-once")
    assert (
        post(url, {"domains": ["placeholder-bank.invalid"], **APPROVED}, key="check-once").get_json()
        == reply.get_json()
    )
    run = finish(reply)
    assert run["status"] == "COMPLETED", run["tasks"]
    campaign = get(f"/campaigns/{run['campaignId']}")
    assert campaign["name"] == "Banking in Singapore"
    leads = get(f"/leads?campaignId={campaign['id']}")["items"]
    assert [x["companyName"] for x in leads] == ["Placeholder Bank"]
    assert leads[0]["status"] == "QUALIFIED"
    assert get(f"/opportunities?campaignId={campaign['id']}")["items"][0]["score"]["tier"] in ("HOT", "WARM")
    assert get(f"/lead-searches/{found['id']}")["companies"][0]["companyId"] == leads[0]["companyId"]


def test_a_company_from_elsewhere_and_a_viewer_are_refused(search, post):
    _state, found = search()
    url = f"/lead-searches/{found['id']}/check"
    assert post(url, {"domains": ["elsewhere.invalid"], **APPROVED}).status_code == 422
    assert post(url, {"domains": ["example-retail.invalid"], **APPROVED}, role="VIEWER").status_code == 403
    assert post("/lead-searches", {"businessDomain": "Banking"}, role="VIEWER").status_code == 403
    assert post(f"/lead-searches/{uuid.uuid4()}/check", {"domains": ["a.invalid"], **APPROVED}).status_code == 404


def test_a_withdrawn_page_disappears_from_the_results(search, get, engine):
    _state, found = search(businessDomain="Agriculture")
    page = uuid.UUID(found["companies"][0]["evidenceId"])
    try:
        with tenant_session(engine, ORG) as session:
            session.get_one(t.Evidence, page).permission_status = "REVOKED"
        assert get(f"/lead-searches/{found['id']}")["companies"] == []
        assert search(businessDomain="Agriculture")[1]["companies"] == []
    finally:
        with tenant_session(engine, ORG) as session:
            session.get_one(t.Evidence, page).permission_status = "ALLOWED"


def test_a_search_makes_no_model_call(search, engine):
    state, _found = search()
    with tenant_session(engine, ORG) as session:
        run = session.get_one(t.AgentExecution, uuid.UUID(state["id"]))
        calls = session.scalars(
            select(t.AgentToolCall.tool_name).join(t.AgentTask).where(t.AgentTask.execution_id == run.id)
        )
        assert (run.tokens_used, sorted(calls)) == (0, ["search_companies", "web_search", "web_search", "web_search"])
