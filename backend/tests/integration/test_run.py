"""Whole campaign runs through the API, the job queue, the worker, Google ADK and the policy gateway."""

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.agents.canned import CannedModel
from app.agents.runtime import AgentRuntime
from app.db import tenant_session
from app.models import tables as t
from app.orchestration.store import LeaseLost, RunStore, claim
from app.seed import fixed_id
from app.tools.gateway import Gateway

ORG = fixed_id("org")


class Interfering(CannedModel):
    """The canned model, except that `before(agent, call_number)` may replace an answer or raise."""

    before: object = None
    calls: dict = {}

    async def generate_content_async(self, llm_request, stream=False):
        from app.agents.canned import _agent_code

        code = _agent_code(llm_request)
        self.calls[code] = self.calls.get(code, 0) + 1
        text = self.before(code, self.calls[code])
        if text is not None:
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
            return
        async for response in super().generate_content_async(llm_request, stream):
            yield response


def interfere(before):
    return Interfering(model="fixture", before=before, calls={})


def state(client, headers, run):
    return client.get(f"/api/v1/executions/{run}", headers=headers).get_json()


def test_full_run_from_search_to_scored_opportunities(client, engine, start, make_worker):
    campaign, run, headers = start()
    assert make_worker().run_next()
    result = state(client, headers, run)
    assert result["status"] == "COMPLETED", result
    assert {k["agentId"] for k in result["tasks"]} == {
        "AG-001", "AG-002", "AG-004", "AG-005", "AG-006", "AG-008", "AG-009", "AG-011"}  # fmt: skip
    assert 0 < result["budget"]["toolCallsUsed"] <= 200

    listed = client.get(f"/api/v1/opportunities?campaignId={campaign}&limit=100", headers=headers).get_json()
    by_company = {}
    for item in listed["items"]:
        by_company.setdefault(item["company"]["domain"], []).append(item)
    assert set(by_company) == {"example-retail.invalid", "placeholder-bank.invalid"}
    assert all(i["score"]["evidenceGatePassed"] and i["score"]["tier"] in ("HOT", "WARM") for i in listed["items"])
    assert all(i["score"]["coverage"] == 0.9 for i in listed["items"])  # contact access is unknown, never guessed

    with tenant_session(engine, ORG) as session:
        signals = {
            (domain, s.title): s.status
            for s, domain in session.execute(
                select(t.BuyingSignal, t.Company.canonical_domain).join(
                    t.Company, t.Company.id == t.BuyingSignal.company_id
                )
            )
        }
        assert signals["sample-logistics.invalid", "Sample Logistics to rebuild its tracking platform"] == "STALE"
        health = signals["demo-health.invalid", "Demo Health Systems begins modernisation programme"]
        assert health == "CONTRADICTED"
        leads = dict(
            session.execute(
                select(t.Company.canonical_domain, t.Lead.status)
                .join(t.Lead, t.Lead.company_id == t.Company.id)
                .where(t.Lead.campaign_id == uuid.UUID(campaign))
            ).all()
        )
        assert leads == {
            "example-retail.invalid": "QUALIFIED",
            "placeholder-bank.invalid": "QUALIFIED",
            "sample-logistics.invalid": "NEEDS_RESEARCH",
            "demo-health.invalid": "NEEDS_RESEARCH",
        }


def test_opportunity_detail_shows_score_and_sources(client, start, make_worker):
    campaign, _run, headers = start()
    make_worker().run_next()
    items = client.get(f"/api/v1/opportunities?campaignId={campaign}", headers=headers).get_json()["items"]
    expansion = next(i for i in items if i["signal"]["type"] == "EXPANSION")
    detail = client.get(f"/api/v1/opportunities/{expansion['id']}", headers=headers).get_json()
    factors = detail["score"]["factors"]
    assert len(factors) == 6
    total = sum((f["value"] or 0) * f["weight"] for f in factors) / 100
    assert detail["score"]["value"] == pytest.approx(total, abs=0.05)
    publishers = {e["publisher"] for e in detail["evidence"]}
    assert {"example-retail.invalid", "newswire-example.invalid"} <= publishers  # both copies, one opportunity
    assert detail["assumptions"]


def test_second_run_adds_a_score_version_and_no_duplicates(client, start, make_worker):
    campaign, _run, headers = start()
    make_worker().run_next()
    first = client.get(f"/api/v1/opportunities?campaignId={campaign}&limit=100", headers=headers).get_json()
    again = client.post(
        f"/api/v1/campaigns/{campaign}/execute",
        json={"mode": "FIXTURE"},
        headers=headers | {"Idempotency-Key": uuid.uuid4().hex},
    )
    assert again.status_code == 202
    make_worker().run_next()
    second = client.get(f"/api/v1/opportunities?campaignId={campaign}&limit=100", headers=headers).get_json()
    versions = {i["id"]: i["score"]["version"] for i in first["items"]}
    assert {i["id"]: i["score"]["version"] for i in second["items"]} == {k: v + 1 for k, v in versions.items()}
    assert {i["id"]: i["score"]["value"] for i in second["items"]} == {
        i["id"]: i["score"]["value"] for i in first["items"]}  # fmt: skip


def test_progress_is_replayed_in_order(client, start, make_worker):
    _campaign, run, headers = start()
    make_worker().run_next()
    url = f"/api/v1/executions/{run}/stream"
    text = client.get(url, headers=headers).get_data(as_text=True)
    ids = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
    assert ids == list(range(1, len(ids) + 1))
    assert "event: RUN_STARTED" in text.split("\n\n")[0]
    assert "event: RUN_FINISHED" in text.strip().split("\n\n")[-1]
    rest = client.get(url, headers=headers | {"Last-Event-ID": str(ids[-2])}).get_data(as_text=True)
    assert rest.count("id: ") == 1


def test_run_continues_after_a_worker_stops(client, engine, start, make_worker):
    _campaign, run, headers = start()
    worker = None

    def stop_at_verification(code, _number):
        if code == "AG-011":
            worker.stop()

    model = interfere(stop_at_verification)
    worker = make_worker(model)
    worker.run_next()
    assert state(client, headers, run)["status"] == "RUNNING"
    second = interfere(lambda *_: None)
    assert make_worker(second).run_next()
    assert state(client, headers, run)["status"] == "COMPLETED"
    assert not {"AG-001", "AG-002", "AG-004"} & set(second.calls)  # finished steps are not repeated


def test_a_worker_that_lost_its_job_cannot_write(engine, start):
    _campaign, run, _headers = start()
    old = claim(engine, "old")
    with tenant_session(engine, ORG) as session:
        expired = datetime.now(UTC) - timedelta(seconds=1)
        session.execute(update(t.Job).where(t.Job.id == old.job_id).values(lease_expires_at=expired))
    new = claim(engine, "new")
    assert (new.job_id, new.fence) == (old.job_id, old.fence + 1)
    stale = RunStore(engine, old, uuid.UUID(run))
    with pytest.raises(LeaseLost), stale.transaction():
        pass
    stale.release()  # must not free the new worker's job
    assert claim(engine, "third") is None
    with tenant_session(engine, ORG) as session:
        session.execute(update(t.Job).where(t.Job.id == new.job_id).values(status="CANCELLED"))


def test_two_workers_share_the_queue_without_doing_a_run_twice(client, engine, start, make_worker):
    runs = [start()[1] for _ in range(4)]

    def drain():
        worker = make_worker()
        while worker.run_next():
            pass

    threads = [threading.Thread(target=drain) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with tenant_session(engine, ORG) as session:
        for run in map(uuid.UUID, runs):
            assert session.get(t.AgentExecution, run).status == "COMPLETED"
            attempts = session.scalars(select(t.AgentTask.attempt).where(t.AgentTask.execution_id == run)).all()
            assert set(attempts) == {1}


def test_cancel_stops_new_steps_and_keeps_finished_work(client, start, make_worker):
    _campaign, run, headers = start()

    def cancel_at_research(code, _number):
        if code == "AG-006":
            client.post(f"/api/v1/executions/{run}/cancel", json={"reason": "Wrong campaign"}, headers=headers)

    make_worker(interfere(cancel_at_research)).run_next()
    result = state(client, headers, run)
    assert result["status"] == "CANCELLED"
    done = {k["agentId"]: k["status"] for k in result["tasks"]}
    assert done["AG-004"] == "COMPLETED"
    assert "AG-009" not in done


def test_cancel_before_a_worker_starts(client, start, make_worker):
    _campaign, run, headers = start()
    reply = client.post(f"/api/v1/executions/{run}/cancel", json={"reason": "Not needed"}, headers=headers)
    assert reply.get_json()["status"] == "CANCELLED"
    make_worker().run_next()  # clears the job
    assert state(client, headers, run)["status"] == "CANCELLED"


@pytest.mark.parametrize(("bad", "status"), [(2, "COMPLETED"), (3, "FAILED")])
def test_a_bad_answer_is_repaired_twice_at_most(client, start, make_worker, bad, status):
    _campaign, run, headers = start()
    model = interfere(lambda code, n: '{"candidates": []}' if code == "AG-004" and n <= bad else None)
    make_worker(model).run_next()
    result = state(client, headers, run)
    assert result["status"] == status
    if status == "FAILED":
        error = next(k["error"] for k in result["tasks"] if k["agentId"] == "AG-004")
        assert error.startswith("INVALID_OUTPUT")
        assert model.calls["AG-004"] == 3


def test_invented_evidence_and_services_are_refused(client, engine, start, make_worker):
    fake = str(uuid.uuid4())
    service = {
        "serviceId": fake,
        "serviceName": "Made up",
        "description": "x",
        "targetIndustries": [],
        "technologies": [],
        "businessProblemsSolved": [],
        "caseStudyReferences": [],
        "evidenceIds": [fake],
    }
    answer = json.dumps({"capabilities": [service], "gaps": []})
    _campaign, run, headers = start()
    make_worker(interfere(lambda code, _n: answer if code == "AG-002" else None)).run_next()
    result = state(client, headers, run)
    assert result["status"] == "FAILED"
    assert "AG-004" not in {k["agentId"] for k in result["tasks"]}


def test_provider_trouble_is_retried_then_reported(client, start, make_worker):
    class Busy(Exception):
        status_code = 429

    def busy(times):
        def before(code, number):
            if code == "AG-002" and number <= times:
                raise Busy("secret provider text")

        return before

    _campaign, run, headers = start()
    make_worker(interfere(busy(3))).run_next()
    result = state(client, headers, run)
    assert result["status"] == "COMPLETED"
    assert next(k["attempt"] for k in result["tasks"] if k["agentId"] == "AG-002") == 4

    _campaign, run, headers = start()
    make_worker(interfere(busy(99))).run_next()
    result = state(client, headers, run)
    assert result["status"] == "FAILED"
    error = next(k["error"] for k in result["tasks"] if k["agentId"] == "AG-002")
    assert error.startswith("RATE_LIMIT") and "secret" not in error


def test_one_failed_company_does_not_stop_the_others(client, start, make_worker):
    campaign, run, headers = start()
    model = interfere(lambda code, n: "not json" if code == "AG-011" and n <= 3 else None)
    settings_free = make_worker(model)
    settings_free._settings = settings_free._settings.model_copy(update={"max_parallel_companies": 1})
    settings_free.run_next()
    result = state(client, headers, run)
    assert result["status"] == "PARTIAL"
    assert client.get(f"/api/v1/opportunities?campaignId={campaign}", headers=headers).get_json()["total"] > 0


def test_a_wrong_plan_falls_back_to_the_fixed_order(client, start, make_worker):
    _campaign, run, headers = start()
    plan = '{"stages": [{"agentId": "AG-009", "dependsOn": [], "reason": "skip"}], "maxCompanies": 5, "stopConditions": []}'  # noqa: E501
    make_worker(interfere(lambda code, _n: plan if code == "AG-001" else None)).run_next()
    result = state(client, headers, run)
    assert result["status"] == "COMPLETED"
    assert "AG-011" in {k["agentId"] for k in result["tasks"]}


def test_run_out_of_tool_calls_ends_cleanly(client, owner_engine, start, make_worker):
    _campaign, run, headers = start()
    with Session(owner_engine) as session, session.begin():
        session.execute(
            update(t.AgentExecution)
            .where(t.AgentExecution.id == uuid.UUID(run))
            .values(budget={"maxToolCalls": 8, "maxTokens": 0, "maxCostUsd": 0})
        )
    make_worker().run_next()
    result = state(client, headers, run)
    assert result["budget"]["toolCallsUsed"] == 8
    assert result["status"] in ("COMPLETED", "PARTIAL", "FAILED")


def test_agent_cannot_raise_a_score(client, start, make_worker):
    """A model that lifts every factor to 100 is refused; no opportunity is saved from its answer."""

    class Greedy(CannedModel):
        async def generate_content_async(self, llm_request, stream=False):
            async for response in super().generate_content_async(llm_request, stream):
                part = response.content.parts[0]
                if part.text and '"SERVICE_MATCH"' in part.text:
                    answer = json.loads(part.text)
                    answer["factors"] = [f | {"value": 100} for f in answer["factors"]]
                    answer |= {"score": 100, "classification": "HOT"}
                    part.text = json.dumps(answer)
                yield response

    campaign, run, headers = start()
    make_worker(Greedy(model="fixture")).run_next()
    result = state(client, headers, run)
    assert result["status"] in ("PARTIAL", "FAILED")
    listed = client.get(f"/api/v1/opportunities?campaignId={campaign}", headers=headers).get_json()
    assert listed["total"] == 0


def test_model_budget_is_held_before_the_call(engine, settings, make_task):
    """With a real provider set, a call that could cost more than the run has left is never made."""
    from app.schemas.contracts import AgentRequest, RequestMetadata

    class Expensive(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            raise AssertionError("the model must not be called")
            yield

    paid = settings.model_copy(update={"model_provider": "gemini", "model_output_usd_per_million": 1000.0})
    ctx = make_task(agent="AG-002", tools=[])
    limits = ctx.constraints.model_copy(update={"max_tokens": 10**6, "max_cost_usd": 1.0})
    request = AgentRequest(
        request_id=uuid.uuid4(), execution_id=ctx.execution_id, task_id=ctx.task_id, organisation_id=ORG,
        campaign_id=None, agent_id="AG-002", constraints=limits,
        input={"organisationId": str(ORG), "mode": "RETRIEVE", "documentIds": [], "query": "x",
               "capabilityVersionId": str(fixed_id("capabilities:1"))},
        metadata=RequestMetadata(requested_by=ctx.user_id, timestamp=datetime.now(UTC), schema_version="v1",
                                 prompt_version="v1", model_id="m", mode="FIXTURE"),
    )  # fmt: skip
    runtime = AgentRuntime(engine, paid, Gateway(engine, paid, []), Expensive(model="m"))
    response = runtime.invoke(request)
    assert (response.status, response.errors[0].code) == ("FAILED", "BUDGET_EXCEEDED")
    with tenant_session(engine, ORG) as session:
        assert session.get(t.AgentExecution, ctx.execution_id).tokens_used == 0


@pytest.mark.parametrize(("status", "kept"), [(429, False), (500, True)])
def test_a_call_the_provider_may_charge_for_stays_in_the_budget(engine, settings, make_task, status, kept):
    from app.schemas.contracts import AgentRequest, RequestMetadata

    class ProviderError(Exception):
        status_code = status

    class Failing(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            raise ProviderError
            yield

    paid = settings.model_copy(update={"model_provider": "gemini", "model_output_usd_per_million": 1.0})
    ctx = make_task(agent="AG-002", tools=[])
    request = AgentRequest(
        request_id=uuid.uuid4(),
        execution_id=ctx.execution_id,
        task_id=ctx.task_id,
        organisation_id=ORG,
        campaign_id=None,
        agent_id="AG-002",
        constraints=ctx.constraints.model_copy(update={"max_tokens": 10**6, "max_cost_usd": 1.0}),
        input={
            "organisationId": str(ORG),
            "mode": "RETRIEVE",
            "documentIds": [],
            "query": "x",
            "capabilityVersionId": str(fixed_id("capabilities:1")),
        },
        metadata=RequestMetadata(
            requested_by=ctx.user_id,
            timestamp=datetime.now(UTC),
            schema_version="v1",
            prompt_version="v1",
            model_id="m",
            mode="FIXTURE",
        ),
    )
    AgentRuntime(engine, paid, Gateway(engine, paid, []), Failing(model="m")).invoke(request)
    with tenant_session(engine, ORG) as session:
        assert (session.get(t.AgentExecution, ctx.execution_id).tokens_used > 0) is kept


def test_campaign_rules(client, sign_in, start):
    campaign, run, headers = start()
    url = f"/api/v1/campaigns/{campaign}/execute"
    key = {"Idempotency-Key": uuid.uuid4().hex}
    first = client.post(url, json={"mode": "FIXTURE"}, headers=headers | key)
    assert client.post(url, json={"mode": "FIXTURE"}, headers=headers | key).get_json() == first.get_json()
    assert client.post(url, json={"mode": "FIXTURE", "maxCompanies": 1}, headers=headers | key).status_code == 409
    fresh = {"Idempotency-Key": uuid.uuid4().hex}
    assert client.post(url, json={"mode": "FIXTURE"}, headers=headers).status_code == 422
    assert client.post(url, json={"mode": "LIVE"}, headers=headers | fresh).status_code == 403
    assert client.post(url, json={"mode": "FIXTURE", "maxCompanies": 6}, headers=headers | fresh).status_code == 422
    assert client.post(url, json={"mode": "FIXTURE"}, headers=sign_in("VIEWER") | fresh).status_code == 403
    for started in (run, first.get_json()["executionId"]):
        client.post(f"/api/v1/executions/{started}/cancel", json={"reason": "test"}, headers=headers)


def test_another_organisation_sees_nothing(app, client, start):
    campaign, run, headers = start()
    token = app.extensions["onduai"].tokens.issue_fixture_token("other|admin")
    other = {"Authorization": f"Bearer {token}"}
    assert client.get(f"/api/v1/executions/{run}", headers=other).status_code == 404
    assert client.get(f"/api/v1/executions/{run}/stream", headers=other).status_code == 404
    assert client.get("/api/v1/campaigns", headers=other).get_json()["total"] == 0
    assert client.get("/api/v1/opportunities", headers=other).get_json()["total"] == 0
    key = {"Idempotency-Key": uuid.uuid4().hex}
    url = f"/api/v1/campaigns/{campaign}/execute"
    assert client.post(url, json={"mode": "FIXTURE"}, headers=other | key).status_code == 404
    client.post(f"/api/v1/executions/{run}/cancel", json={"reason": "test"}, headers=headers)


def test_pages_do_not_repeat_or_skip(client, start):
    runs = [start() for _ in range(3)]
    headers = runs[0][2]
    seen, cursor = [], ""
    while cursor is not None:
        got = client.get(f"/api/v1/campaigns?limit=2{cursor and '&cursor=' + cursor}", headers=headers).get_json()
        seen += [c["id"] for c in got["items"]]
        cursor = got["nextCursor"]
    assert len(seen) == len(set(seen)) == got["total"]
    assert client.get("/api/v1/campaigns?cursor=bad", headers=headers).status_code == 422
    for _campaign, run, _headers in runs:
        client.post(f"/api/v1/executions/{run}/cancel", json={"reason": "test"}, headers=headers)


def test_every_tool_call_was_recorded(engine):
    with tenant_session(engine, ORG) as session:
        calls = session.scalar(select(func.count()).select_from(t.AgentToolCall))
        logged = session.scalar(
            select(func.count())
            .select_from(t.AuditLog)
            .where(t.AuditLog.action == "TOOL_CALL", t.AuditLog.execution_id.is_not(None))
        )
        assert calls == logged > 0


class WrongDate(CannedModel):
    """Gives the first news signal a wrong date once, as a small model did with an old article."""

    changed: list = []

    async def generate_content_async(self, llm_request, stream=False):
        async for response in super().generate_content_async(llm_request, stream):
            part = response.content.parts[0]
            if part.text and not self.changed and '"signals": [{' in part.text:
                answer = json.loads(part.text)
                answer["signals"][0]["publishedAt"] = "2026-12-28T00:00:00Z"
                self.changed.append(1)
                part.text = json.dumps(answer)
            yield response


def test_a_news_date_must_be_the_date_of_its_source(client, start, make_worker, monkeypatch):
    from app.agents import runtime

    refused, parse = [], runtime._parse

    def watched(agent, *rest):
        output, problems = parse(agent, *rest)
        refused.extend(problems)
        return output, problems

    monkeypatch.setattr(runtime, "_parse", watched)
    while make_worker().run_next():  # work that earlier tests left in the queue
        pass
    _campaign, run, headers = start()
    model = WrongDate(model="fixture", changed=[])
    make_worker(model).run_next()
    assert state(client, headers, run)["status"] == "COMPLETED"
    assert model.changed and [r for r in refused if "publishedAt is not the date of its source. Write 20" in r]
