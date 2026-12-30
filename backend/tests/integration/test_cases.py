"""Difficult source material from the specification's test list, each with its own small set of fictional pages."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import select

from app.agents.canned import CannedModel
from app.agents.runtime import AgentRuntime
from app.db import tenant_session
from app.knowledge.index import KnowledgeIndex
from app.models import tables as t
from app.seed import fixed_id
from app.tools.contracts import ToolError
from app.tools.fixtures.adapter import FixtureAdapter
from app.tools.gateway import Gateway
from app.tools.internal import InternalAdapter
from app.worker import Worker

ORG = fixed_id("org")
DATASET = Path("app/tools/fixtures/dataset.json")


@pytest.fixture
def world(engine, settings, embedder, start):
    """Run a campaign on one invented company. Returns the run, its leads, signals and claims, and the opportunities."""

    def run(pages, companies=1, adapter=FixtureAdapter):
        key = uuid.uuid4().hex[:8]
        domain, name = f"case-{key}.invalid", f"Case {key}"
        about = {"key": "about", "domain": domain, "path": "/about", "type": "COMPANY_SITE", "published": None}
        about |= {"title": f"About {name}", "text": f"{name} is a banking company in Singapore with 900 employees."}
        shared = {"name": name, "industry": "Banking", "geography": "Singapore", "employees": 900, "page": "about"}
        listed = [shared | {"domain": d} for d in (domain, f"www.{domain}", domain.upper())[:companies]]
        text = json.dumps(pages).replace("{name}", name).replace("{domain}", domain)
        data = json.loads(DATASET.read_text(encoding="utf-8"))
        data |= {"companies": listed, "pages": [about, *json.loads(text)], "people": [], "crm": []}
        index = KnowledgeIndex(engine, settings, embedder)
        gateway = Gateway(engine, settings, [adapter(data), InternalAdapter(engine, index)])
        runtime = AgentRuntime(engine, settings, gateway, CannedModel(model="fixture"))
        campaign, run_id, _headers = start()
        worker = Worker(engine, settings, runtime)
        with tenant_session(engine, ORG) as session:
            waiting = session.get_one(t.AgentExecution, uuid.UUID(run_id))
        while waiting.finished_at is None:
            assert worker.run_next()
            with tenant_session(engine, ORG) as session:
                waiting = session.get_one(t.AgentExecution, uuid.UUID(run_id))
        with tenant_session(engine, ORG) as session:
            company = select(t.Company.id).where(t.Company.canonical_domain == domain)
            return {
                "status": waiting.status,
                "leads": session.scalars(select(t.Lead).where(t.Lead.campaign_id == uuid.UUID(campaign))).all(),
                "signals": session.scalars(select(t.BuyingSignal).where(t.BuyingSignal.company_id.in_(company))).all(),
                "claims": session.scalars(select(t.Claim).where(t.Claim.company_id.in_(company))).all(),
                "research": session.scalars(
                    select(t.AgentTask.output).where(
                        t.AgentTask.execution_id == uuid.UUID(run_id), t.AgentTask.agent_code == "AG-005"
                    )
                ).first(),
                "opportunities": session.scalars(
                    select(t.Opportunity).where(t.Opportunity.company_id.in_(company))
                ).all(),
            }

    return run


def tender(title, deadline, **changes):
    page = {"key": title, "domain": "tenders-case.invalid", "path": f"/{uuid.uuid4().hex}", "type": "TENDER"}
    page |= {"title": f"{title} for {{name}}", "published": "2026-12-01", "deadline": deadline}
    page |= {"geography": "Singapore", "text": f"{{name}} asks for offers to rebuild business applications. {title}."}
    return page | changes


def test_one_company_under_several_addresses_is_one_lead(world):
    """TC-002."""
    found = world([], companies=3)
    assert len(found["leads"]) == 1


def test_an_unavailable_company_source_leaves_a_gap_and_no_invented_fact(world):
    """TC-003."""

    class Down(FixtureAdapter):
        def run(self, ctx, tool, args):
            if tool in ("get_company_profile", "search_news"):
                raise ToolError("SOURCE_UNAVAILABLE", "The site does not answer")
            return super().run(ctx, tool, args)

    found = world([], adapter=Down)
    assert found["status"] in ("COMPLETED", "PARTIAL")
    assert "No company profile was found" in found["research"]["gaps"]
    assert found["claims"] == [] and found["opportunities"] == []


def test_a_closed_tender_is_not_an_opportunity(world):
    """TC-005, first part. The same tender with an open date is the control."""
    assert world([tender("Application modernisation", "2026-12-20")])["opportunities"] == []
    assert len(world([tender("Application modernisation", "2027-02-20")])["opportunities"]) == 1


def test_an_event_without_a_date_cannot_be_hot(world, engine):
    """TC-005, second part."""
    found = world([tender("Application modernisation", "2027-02-20", published=None)])
    assert [s.status for s in found["signals"]] == ["PARTIALLY_VERIFIED"]
    assert found["opportunities"] == []


def test_equal_requests_at_the_same_moment_start_one_run(client, app, start):
    """TC-018."""
    campaign, _run, headers = start()
    key = {"Idempotency-Key": uuid.uuid4().hex}

    def ask(companies):
        with app.test_client() as own:
            body = {"mode": "FIXTURE", "maxCompanies": companies}
            return own.post(f"/api/v1/campaigns/{campaign}/execute", json=body, headers=headers | key)

    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(ask, [3] * 8))
    assert {r.status_code for r in replies} == {202}
    assert len({r.get_json()["executionId"] for r in replies}) == 1
    assert ask(4).status_code == 409


def test_a_sample_run_opens_no_connection_to_the_internet(world, monkeypatch):
    """TC-025. Every connection of a whole run goes to this machine."""
    import socket

    real, seen = socket.socket.connect, set()

    def connect(self, address):
        if isinstance(address, tuple):
            seen.add(address[0])
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    assert world([tender("Application modernisation", "2027-02-20")])["opportunities"]
    assert seen <= {"127.0.0.1", "::1", "localhost"}
