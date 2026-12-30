"""Deleting old data: off until an admin turns it on, and only what is really old."""

import io
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db import tenant_session
from app.models import tables as t
from app.seed import fixed_id
from app.services.retention import purge_all

ORG, OTHER = fixed_id("org"), fixed_id("org:other")
OLD = "now() - interval '200 days'"
RESEARCH = ("leads", "claims", "buying_signals", "contacts", "opportunities", "watchlists")


@pytest.fixture
def owner(owner_engine):
    def run(*statements, **values):
        with Session(owner_engine) as session, session.begin():
            return [session.execute(text(s), values) for s in statements][-1]

    return run


@pytest.fixture
def quiet(owner):
    """Other tests leave invented runs that never end. Afterwards nothing is chosen, as in a new installation."""
    owner("UPDATE agent_executions SET status = 'FAILED', finished_at = now() WHERE finished_at IS NULL")
    yield
    owner("DELETE FROM retention_runs", "DELETE FROM retention_settings")


@pytest.fixture
def make_old(owner):
    def make(company, run):
        of_company = "WHERE opportunity_id IN (SELECT id FROM opportunities WHERE company_id = :c)"
        owner(
            # Other tests watch the sample companies, talk with them or block them. That would keep the company.
            "DELETE FROM watchlists WHERE company_id = :c",
            "DELETE FROM suppression_entries WHERE company_id = :c",
            f"DELETE FROM conversation_events WHERE conversation_id IN (SELECT id FROM conversations {of_company})",
            f"DELETE FROM conversations {of_company}",
            *(f"UPDATE {table} SET updated_at = {OLD} WHERE company_id = :c" for table in RESEARCH),
            f"UPDATE buying_signals SET last_seen_at = {OLD} WHERE company_id = :c",
            f"UPDATE companies SET updated_at = {OLD} WHERE id = :c",
            f"UPDATE opportunity_scores SET created_at = {OLD} {of_company}",
            f"UPDATE feedback SET created_at = {OLD} {of_company}",
            f"UPDATE outreach_drafts SET updated_at = {OLD} {of_company}",
            f"UPDATE agent_executions SET finished_at = {OLD} WHERE id = :r",
            f"UPDATE evidence SET updated_at = {OLD}, retrieved_at = {OLD}",
            c=company,
            r=run,
        )

    return make


@pytest.fixture
def choose(client, sign_in, owner):
    def choose(enabled=True, days=90, ready=True):
        body = {"enabled": enabled, "days": days, "reason": "The team agreed"}
        reply = client.put("/api/v1/retention", json=body, headers=sign_in("ADMIN"))
        assert reply.status_code == 200, reply.get_json()
        if ready:
            owner("UPDATE retention_settings SET created_at = now() - interval '25 hours'")
        return reply.get_json()

    return choose


def left(engine, company):
    with tenant_session(engine, ORG) as session:
        return session.get(t.Company, uuid.UUID(company)) is not None


def test_nothing_is_deleted_until_an_admin_turns_it_on(
    opportunity, engine, settings, get, make_old, choose, quiet, client, sign_in
):
    found = opportunity()
    company = found["company"]["id"]
    make_old(company, found["run"])
    for role in ("SALES", "VIEWER"):
        assert client.get("/api/v1/retention", headers=sign_in(role)).status_code == 403
        assert client.get("/api/v1/retention/preview?days=90", headers=sign_in(role)).status_code == 403
    assert get("/retention", "ADMIN") == {"enabled": False, "days": 90, "chosenAt": None, "lastRun": None}
    purge_all(engine, settings)
    assert left(engine, company)
    seen = get("/retention/preview?days=90", "ADMIN")
    assert seen["companies"] >= 1 and seen["opportunities"] >= 1
    assert left(engine, company)  # looking deletes nothing
    assert get("/retention/preview?days=300", "ADMIN")["companies"] == 0
    choose(ready=False)
    purge_all(engine, settings)
    assert left(engine, company)  # one day to change one's mind
    choose(enabled=False)
    purge_all(engine, settings)
    assert left(engine, company)


def test_old_data_goes_everywhere_and_new_data_stays(
    opportunity, engine, settings, get, make_old, choose, quiet, owner, post
):
    new = opportunity(name="Example Retail Technologies")
    with tenant_session(engine, ORG) as session:
        others = session.scalars(select(t.Company.id).where(t.Company.id != uuid.UUID(new["company"]["id"]))).all()
        old = next(str(c) for c in others if session.scalar(select(func.count()).where(t.Opportunity.company_id == c)))
        current = session.scalar(select(t.Opportunity.id).where(t.Opportunity.company_id == uuid.UUID(old)).limit(1))
    body = {"outcome": "ACCEPTED", "notes": None, "scoreVersionId": get(f"/opportunities/{current}")["score"]["id"]}
    post(f"/opportunities/{current}/feedback", body)
    make_old(old, new["run"])
    owner(
        "INSERT INTO companies (organisation_id, canonical_domain, legal_name, identity_status, updated_at) "
        f"VALUES (:o, 'old.example', 'Old', 'VERIFIED', {OLD}) ON CONFLICT DO NOTHING",
        o=OTHER,
    )
    kept_sources = "SELECT count(*) FROM claim_evidence WHERE organisation_id = :o"
    expected = get("/retention/preview?days=90", "ADMIN")
    choose()
    purge_all(engine, settings)
    state = get("/retention", "ADMIN")
    assert state["lastRun"]["counts"] == expected
    assert not left(engine, old) and left(engine, new["company"]["id"])
    assert get(f"/opportunities/{new['id']}")["score"]
    assert owner(kept_sources, o=ORG).scalar_one() > 0
    # The run still belongs to a company that stays, so its details stay too.
    assert get(f"/executions/{new['run']}")["detailsDeletedAt"] is None
    assert owner("SELECT count(*) FROM companies WHERE organisation_id = :o", o=OTHER).scalar_one() == 1
    # At most once a day.
    purge_all(engine, settings)
    assert owner("SELECT count(*) FROM retention_runs").scalar_one() == 1
    assert owner("SELECT count(*) FROM audit_logs WHERE action = 'DELETE_OLD_DATA'").scalar_one() == 1


def test_a_run_without_results_keeps_only_its_outline(engine, settings, get, make_task, choose, quiet, owner):
    ctx = make_task(status="COMPLETED", snapshot={"modelId": "fixture", "picked": [{"domain": "gone.example"}]},
                    budget={"maxToolCalls": 1, "maxTokens": 1, "maxCostUsd": 0})  # fmt: skip
    owner(f"UPDATE agent_executions SET finished_at = {OLD} WHERE id = :r", r=ctx.execution_id)
    choose()
    purge_all(engine, settings)
    run = get(f"/executions/{ctx.execution_id}")
    assert run["detailsDeletedAt"] and run["tasks"] == [] and run["status"] == "COMPLETED"
    kept = owner("SELECT snapshot FROM agent_executions WHERE id = :r", r=ctx.execution_id).scalar_one()
    assert "picked" not in kept


@pytest.mark.parametrize(
    "why",
    [
        "INSERT INTO watchlists (organisation_id, company_id, timezone, next_run_at) VALUES (:o, :c, 'UTC', now())",
        "INSERT INTO conversations (organisation_id, opportunity_id, stage, updated_at) "
        f"SELECT :o, id, 'WON', {OLD} FROM opportunities WHERE company_id = :c LIMIT 1 "
        f"ON CONFLICT (opportunity_id) DO UPDATE SET stage = 'WON', updated_at = {OLD}",
        "INSERT INTO suppression_entries (organisation_id, company_id, reason) VALUES (:o, :c, 'Asked us to stop')",
    ],
    ids=["watched", "won", "do-not-contact"],
)
def test_these_companies_stay(why, opportunity, engine, settings, make_old, choose, quiet, owner):
    found = opportunity()
    company = found["company"]["id"]
    make_old(company, found["run"])
    owner(why, o=ORG, c=company)
    choose()
    purge_all(engine, settings)
    assert left(engine, company)
    with tenant_session(engine, ORG) as session:
        research = session.scalar(select(func.count()).where(t.Claim.company_id == uuid.UUID(company)))
    assert (research == 0) == ("suppression" in why)  # "do not contact" keeps the name, not the research
    owner("DELETE FROM watchlists WHERE company_id = :c", c=company)
    owner("DELETE FROM suppression_entries WHERE company_id = :c", c=company)


def test_a_withdrawn_document_loses_its_text_and_file(client, sign_in, engine, settings, choose, quiet, owner):
    headers = sign_in("ADMIN")
    form = {"file": (io.BytesIO(uuid.uuid4().hex.encode()), "old.md"), "title": "Old"}
    made = client.post("/api/v1/knowledge/documents", data=form, headers=headers).get_json()
    client.post(f"/api/v1/knowledge/documents/{made['id']}/withdraw", json={"version": 1, "reason": "Old"},
                headers=headers)  # fmt: skip
    with tenant_session(engine, ORG) as session:
        file = Path(settings.file_dir) / session.get_one(t.KnowledgeDocument, uuid.UUID(made["id"])).storage_key
    assert file.exists()
    owner(f"UPDATE knowledge_documents SET updated_at = {OLD} WHERE id = :d", d=made["id"])
    choose()
    purge_all(engine, settings)
    assert not file.exists()
    shown = client.get(f"/api/v1/knowledge/documents/{made['id']}", headers=headers)
    assert shown.status_code == 200 and shown.get_json()["preview"] == []


def test_the_application_still_cannot_delete_by_itself(engine, choose, quiet):
    for statement in ("DELETE FROM audit_logs", "DELETE FROM opportunity_scores", "DELETE FROM retention_runs"):
        with pytest.raises(DBAPIError, match="permission denied"), tenant_session(engine, ORG) as session:
            session.execute(text(statement))
    for days in (0, 29, -1):
        with pytest.raises(DBAPIError, match="30 to 3650"), tenant_session(engine, ORG) as session:
            session.execute(select(func.purge_old_data(days)))
    with pytest.raises(DBAPIError, match="no organisation"), Session(engine) as session:
        session.execute(select(func.purge_old_data()))


def test_nothing_is_deleted_while_a_run_is_working(engine, settings, make_task, choose, quiet, owner):
    make_task()
    choose()
    purge_all(engine, settings)
    assert owner("SELECT count(*) FROM retention_runs").scalar_one() == 0
