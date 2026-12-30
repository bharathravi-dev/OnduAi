"""Real PostgreSQL, Redis and Qdrant from compose.test.yaml. A new database is built for every test session."""

import os
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agents.canned import CannedModel
from app.agents.registry import get_agent
from app.agents.runtime import AgentRuntime
from app.config import Settings
from app.db import make_engine
from app.knowledge.index import Embedder, KnowledgeIndex
from app.main import create_app
from app.models import tables as t
from app.orchestration import run as run_module
from app.schemas.contracts import Constraints, RunMode
from app.seed import fixed_id, seed
from app.tools.contracts import TaskContext
from app.tools.gateway import Gateway
from app.tools.sources import built_in
from app.worker import Worker

HOST = os.environ.get("TEST_HOST", "localhost")
DB = "onduai_test"
OWNER = f"postgresql+psycopg://onduai_owner:owner@{HOST}:55432/{DB}"
APP = f"postgresql+psycopg://onduai_app:app@{HOST}:55432/{DB}"


def pytest_collection_modifyitems(items):
    for item in items:
        if "integration" in str(item.path):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def owner_engine():
    with psycopg.connect(f"postgresql://onduai_owner:owner@{HOST}:55432/onduai", autocommit=True) as connection:
        connection.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        connection.execute(f"CREATE DATABASE {DB}")
    os.environ["MIGRATION_DATABASE_URL"] = OWNER
    config = Config("alembic.ini")
    command.upgrade(config, "head")
    command.downgrade(config, "base")  # proves the rollback works
    command.upgrade(config, "head")
    engine = create_engine(OWNER)
    with Session(engine) as session, session.begin():
        seed(session)
        session.add(
            t.Organisation(id=fixed_id("org:other"), slug="other", name="Other", mode="FIXTURE", policy_version="v1")
        )
        session.flush()
        session.add(
            t.User(
                id=fixed_id("user:other"),
                organisation_id=fixed_id("org:other"),
                oidc_subject="other|admin",
                display_name="Other",
                role="ADMIN",
            )
        )
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def settings(tmp_path_factory):
    return Settings(
        app_env="test",
        database_url=APP,
        redis_url=f"redis://{HOST}:56379/0",
        qdrant_url=f"http://{HOST}:56333",
        fixture_auth_secret="t" * 40,
        file_dir=str(tmp_path_factory.mktemp("files")),
        model_cache_dir=".models",
    )


@pytest.fixture(scope="session")
def engine(owner_engine, settings):
    engine = make_engine(APP)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def embedder(settings):
    """The real local models. They are downloaded once, about 150 MB, into backend/.models."""
    return Embedder(settings)


@pytest.fixture(scope="session")
def app(owner_engine, settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def sign_in(client):
    def headers(role):
        token = client.post("/api/v1/auth/demo", json={"role": role}).get_json()["accessToken"]
        return {"Authorization": f"Bearer {token}"}

    return headers


@pytest.fixture
def make_task(owner_engine):
    """Create a running task and return the context the orchestrator would give the gateway."""

    def make(agent="AG-004", org="org", user="user:admin", run_calls=200, task_calls=15, tools=None, **run):
        org_id, user_id = fixed_id(org), fixed_id(user)
        execution_id, task_id = uuid.uuid4(), uuid.uuid4()
        with Session(owner_engine) as session, session.begin():
            session.add(
                t.AgentExecution(
                    **{
                        "id": execution_id,
                        "organisation_id": org_id,
                        "requested_by": user_id,
                        "status": "RUNNING",
                        "snapshot": {},
                        "idempotency_key": str(execution_id),
                        "request_hash": "x",
                        "budget": {"maxToolCalls": run_calls},
                        "mode": "FIXTURE",
                    }
                    | run
                )
            )
            session.flush()
            session.add(
                t.AgentTask(
                    id=task_id,
                    organisation_id=org_id,
                    execution_id=execution_id,
                    agent_code=agent,
                    status="RUNNING",
                    input={},
                )
            )
        return TaskContext(
            organisation_id=org_id,
            user_id=user_id,
            execution_id=execution_id,
            task_id=task_id,
            agent_code=agent,
            mode=RunMode.FIXTURE,
            trace_id=uuid.uuid4().hex,
            constraints=Constraints(
                deadline_at=datetime.now(UTC) + timedelta(minutes=2),
                max_results=20,
                max_tool_calls=task_calls,
                max_tokens=0,
                max_cost_usd=0,
                allowed_tools=sorted(get_agent(agent).max_tools) if tools is None else tools,
            ),
        )

    return make


@pytest.fixture(autouse=True)
def quick_retries(monkeypatch):
    monkeypatch.setattr(run_module, "RETRY_DELAYS", (0.01, 0.01, 0.01))


@pytest.fixture
def make_worker(engine, settings, embedder):
    def make(model=None):
        gateway = Gateway(engine, settings, built_in(engine, KnowledgeIndex(engine, settings, embedder), settings))
        runtime = AgentRuntime(engine, settings, gateway, model or CannedModel(model="fixture"))
        return Worker(engine, settings, runtime)

    return make


@pytest.fixture
def start(client, sign_in):
    """Create a campaign and queue a run for it."""

    def begin(limit=5, optional=(), **changes):
        headers = sign_in("SALES")
        body = {
            "name": "Cloud work",
            "objective": "Find companies that need cloud and application work",
            "icpId": str(fixed_id("icp:1")),
            "capabilityVersionId": str(fixed_id("capabilities:1")),
            "scoringConfigId": str(fixed_id("scoring:1")),
            "limits": {"maxCompanies": limit},
        } | changes
        made = client.post("/api/v1/campaigns", json=body, headers=headers | {"Idempotency-Key": uuid.uuid4().hex})
        assert made.status_code == 201, made.get_json()
        campaign = made.get_json()["id"]
        url = f"/api/v1/campaigns/{campaign}/execute"
        run = client.post(
            url,
            json={"mode": "FIXTURE", "enabledOptionalAgents": list(optional)},
            headers=headers | {"Idempotency-Key": uuid.uuid4().hex},
        )
        assert run.status_code == 202, run.get_json()
        return campaign, run.get_json()["executionId"], headers

    return begin


@pytest.fixture
def post(client, sign_in):
    def post(url, body=None, role="SALES", key=None, method="post"):
        headers = sign_in(role) | {"Idempotency-Key": key or uuid.uuid4().hex}
        return getattr(client, method)(f"/api/v1{url}", json=body or {}, headers=headers)

    return post


@pytest.fixture
def get(client, sign_in):
    return lambda url, role="SALES": client.get(f"/api/v1{url}", headers=sign_in(role)).get_json()


@pytest.fixture
def finish(get, make_worker):
    """Run what is waiting until this run has ended."""

    def finish(reply, model=None):
        assert reply.status_code == 202, reply.get_json()
        worker, run = make_worker(model), reply.get_json()["executionId"]
        for _ in range(10):
            state = get(f"/executions/{run}")
            if state["finishedAt"]:
                return state
            assert worker.run_next()
        raise AssertionError(state)

    return finish


@pytest.fixture
def opportunity(start, make_worker, get):
    """An opportunity of the sample retailer from a finished run."""

    def make(name="Example Retail Technologies", **options):
        campaign, run, _headers = start(**options)
        worker = make_worker()
        while not get(f"/executions/{run}")["finishedAt"]:
            assert worker.run_next()
        found = get(f"/opportunities?campaignId={campaign}&limit=100")["items"]
        return next(o for o in found if o["company"]["name"] == name) | {"campaign": campaign, "run": run}

    return make
