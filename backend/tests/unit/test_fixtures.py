import socket
import uuid

import pytest

from app.agents.registry import all_agents
from app.tools import contracts as c
from app.tools.fixtures.adapter import FixtureAdapter


@pytest.fixture
def sources(monkeypatch):
    def no_network(*_args, **_kwargs):
        raise AssertionError("fixture sources must not use the network")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    return FixtureAdapter()


def call(sources, tool, **args):
    return sources.run(None, tool, c.TOOLS[tool][0](**args))


def test_every_tool_an_agent_may_use_has_a_contract():
    assert set().union(*(a.max_tools for a in all_agents().values())) == set(c.TOOLS)


def test_only_reserved_domains_are_used(sources):
    assert all(d.endswith(".invalid") for d in sources.allowed_domains)


def test_results_repeat_exactly(sources):
    searches = [call(FixtureAdapter(), "web_search", query="cloud platform") for _ in range(2)]
    assert searches[0] == searches[1]
    assert searches[0].data


def test_company_search_applies_the_customer_profile(sources):
    result = call(sources, "search_companies", query="software india", geographies=["India"], min_employees=100)
    names = {co["name"] for co in result.data}
    assert "Example Retail Technologies" in names
    assert not names & {"Placeholder Bank", "Mock Gaming Studio"}


def test_dataset_covers_the_difficult_cases(sources):
    news = {"query": "platform programme commerce", "since": "2025-01-01", "until": "2026-12-29"}
    pages = {s.key: s for s in call(sources, "search_news", **news).sources}
    assert pages["retail-expansion"].content_hash == pages["retail-syndicated"].content_hash  # duplicate
    assert {"health-claim", "health-denial"} <= set(pages)  # contradiction
    recent = call(sources, "search_news", **(news | {"since": "2026-09-30"}))
    assert "logistics-old" not in {s.key for s in recent.sources}  # stale


def test_jobs_tenders_crm_and_profile(sources):
    jobs = call(sources, "search_job_postings", domain="example-retail.invalid", since="2026-12-19")
    assert [j["role"] for j in jobs.data] == ["Senior Cloud Engineer"]
    tenders = call(sources, "search_tenders", query="bank modernisation", geography="Singapore")
    assert tenders.data[0]["deadline"] == "2027-01-29"
    assert call(sources, "search_crm", domain="placeholder-bank.invalid").data == [{"relationship": "EXISTING_CONTACT"}]
    profile = call(sources, "get_company_profile", company_id=uuid.uuid4(), domain="demo-health.invalid")
    assert profile.data["employeeCount"] == 1300


def test_nothing_found_is_an_honest_empty_result(sources):
    assert call(sources, "web_search", query="zzzz").data == []
    with pytest.raises(c.ToolError):
        call(sources, "fetch_webpage", url="https://example-retail.invalid/missing")
