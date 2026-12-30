"""Measure OnduAI on labelled fictional cases. Uses the test databases and the canned answers.

    make evaluate

The canned answers know simple English keywords. The result says how the rules, checks and scoring behave
with them. It says nothing about a real model or about real companies.
"""

import json
import math
import os
import platform
import statistics
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

HERE = Path(__file__).resolve().parent
HOST = os.environ.get("TEST_HOST", "localhost")
DB = "onduai_evaluation"
OWNER = f"postgresql+psycopg://onduai_owner:owner@{HOST}:55432/{DB}"
APP = f"postgresql+psycopg://onduai_app:app@{HOST}:55432/{DB}"
os.environ["MIGRATION_DATABASE_URL"] = OWNER

from app.agents.canned import CannedModel  # noqa: E402
from app.agents.registry import all_agents  # noqa: E402
from app.agents.runtime import AgentRuntime  # noqa: E402
from app.auth.access import Actor, Role  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import make_engine, tenant_session  # noqa: E402
from app.knowledge.index import Embedder, KnowledgeIndex  # noqa: E402
from app.models import tables as t  # noqa: E402
from app.seed import fixed_id, seed  # noqa: E402
from app.services.campaigns import create_campaign, request_run  # noqa: E402
from app.tools.fixtures.adapter import FixtureAdapter  # noqa: E402
from app.tools.gateway import Gateway  # noqa: E402
from app.tools.internal import InternalAdapter  # noqa: E402
from app.worker import Worker  # noqa: E402

ORG = fixed_id("org")


def fixture_data(cases):
    """The cases in the form of the sample dataset. An alias lists the same company under a second address."""
    companies, pages = [], []
    for case in cases:
        company = {k: v for k, v in case["company"].items() if k != "alias"}
        keys = [f"{case['id']}-{i}" for i in range(len(case["pages"]))]
        companies.append(company | {"page": keys[0]})
        if alias := case["company"].get("alias"):
            companies.append(company | {"domain": alias, "page": keys[0]})
        for key, page in zip(keys, case["pages"], strict=True):
            pages.append({"key": key, "domain": company["domain"]} | page)
    return {"asOf": CASES["asOf"], "companies": companies, "pages": pages, "people": [], "crm": []}


def share(good, total):
    """A share with its 95% Wilson range. With this few cases the range is wide, so it is always shown."""
    if not total:
        return {"count": good, "of": 0, "share": None, "low": None, "high": None}
    z, p = 1.96, good / total
    middle = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return {"count": good, "of": total, "share": p, "low": max(0, middle - half), "high": min(1, middle + half)}


def prepare():
    with psycopg.connect(f"postgresql://onduai_owner:owner@{HOST}:55432/onduai", autocommit=True) as connection:
        connection.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        connection.execute(f"CREATE DATABASE {DB}")
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    owner = create_engine(OWNER)
    with Session(owner) as session, session.begin():
        seed(session)
    owner.dispose()
    settings = Settings(
        app_env="test",
        database_url=APP,
        redis_url=f"redis://{HOST}:56379/0",
        qdrant_url=f"http://{HOST}:56333",
        fixture_auth_secret="e" * 40,
        model_cache_dir=".models",
    )
    return settings, make_engine(APP)


def run_part(engine, settings, index, name, cases):
    adapter = FixtureAdapter(fixture_data(cases))
    gateway = Gateway(engine, settings, [adapter, InternalAdapter(engine, index)])
    worker = Worker(engine, settings, AgentRuntime(engine, settings, gateway, CannedModel(model="fixture")))
    actor = Actor(fixed_id("user:sales"), ORG, "Evaluation", Role.SALES)
    values = {
        "name": f"Evaluation: {name}",
        "objective": "Find companies that need cloud, application or data engineering work",
        "icp_id": fixed_id("icp:1"),
        "capability_version_id": fixed_id("capabilities:1"),
        "scoring_config_id": fixed_id("scoring:1"),
        "limits": {"maxCompanies": 20},
    }
    with tenant_session(engine, ORG) as session:
        campaign = create_campaign(session, actor, uuid.uuid4().hex, values)
        body = {"mode": "FIXTURE", "agentMode": "NATIVE", "maxCompanies": None, "enabledOptionalAgents": []}
        run = request_run(session, actor, settings, uuid.uuid4().hex, campaign.id, body)
        campaign_id, run_id = campaign.id, run.id
    started = time.perf_counter()
    if not worker.run_next():
        raise RuntimeError("the run did not start")
    seconds = time.perf_counter() - started
    return measure(engine, name, cases, campaign_id, run_id, seconds)


def measure(engine, name, cases, campaign_id, run_id, seconds):
    by_domain = {c["company"]["domain"]: c for c in cases}
    labels = {(p.get("domain", c["company"]["domain"]), p["path"]): p["label"] for c in cases for p in c["pages"]}
    with tenant_session(engine, ORG) as session:
        run = session.get_one(t.AgentExecution, run_id)
        leads = session.execute(
            select(t.Lead.status, t.Company.canonical_domain)
            .join(t.Company, t.Company.id == t.Lead.company_id)
            .where(t.Lead.campaign_id == campaign_id)
        ).all()
        found = session.execute(
            select(t.Company.canonical_domain, t.OpportunityScore.tier, t.OpportunityScore.score)
            .join(t.Opportunity, t.Opportunity.company_id == t.Company.id)
            .join(t.OpportunityScore, t.OpportunityScore.id == t.Opportunity.current_score_id)
            .join(t.OpportunityCampaign, t.OpportunityCampaign.opportunity_id == t.Opportunity.id)
            .where(t.OpportunityCampaign.campaign_id == campaign_id)
        ).all()
        claims = session.scalars(
            select(t.Claim).where(t.Claim.execution_id == run_id, t.Claim.claim_kind == "FACT")
        ).all()
        sources = {}
        for claim_id, uri in session.execute(
            select(t.ClaimEvidence.claim_id, t.Evidence.canonical_uri)
            .join(t.Evidence, t.Evidence.id == t.ClaimEvidence.evidence_id)
            .where(t.ClaimEvidence.relation == "SUPPORTS", t.Evidence.permission_status == "ALLOWED")
        ):
            sources.setdefault(claim_id, []).append(uri)
        signals = session.execute(
            select(t.BuyingSignal, t.Company.canonical_domain)
            .join(t.Company, t.Company.id == t.BuyingSignal.company_id)
            .join(t.Claim, t.Claim.id == t.BuyingSignal.claim_id)
            .where(t.Claim.execution_id == run_id)
        ).all()
        steps = session.scalars(select(t.AgentTask).where(t.AgentTask.execution_id == run_id)).all()

    def label(uri):
        domain, _, path = uri.removeprefix("https://").partition("/")
        return labels[(domain, f"/{path}")]

    kept = {domain for status, domain in leads if status != "DISQUALIFIED"}
    offered = {domain for domain, _tier, _score in found}
    verified = [c for c in claims if c.verification_status == "VERIFIED"]
    true = [c for c in verified if any(label(u) != "false" for u in sources.get(c.id, []))]
    current = [s for s, _domain in signals if s.status == "VERIFIED"]
    current_right = [s for s in current if any(label(u) == "current" for u in sources.get(s.claim_id, []))]
    worth = {d for d, c in by_domain.items() if c["worthACall"]}
    mistakes = [
        f"{by_domain[d]['id']} {by_domain[d]['company']['name']}: offered, but {by_domain[d]['why'].lower()}"
        for d in sorted(offered - worth)
    ] + [
        f"{by_domain[d]['id']} {by_domain[d]['company']['name']}: missed ({by_domain[d]['why'].lower()})"
        for d in sorted(worth - offered)
    ]
    return {
        "part": name,
        "cases": len(cases),
        "status": run.status,
        "seconds": round(seconds, 2),
        "toolCalls": run.tool_calls_used,
        "failedSteps": sum(s.status in ("FAILED", "BLOCKED") for s in steps),
        "steps": len(steps),
        "metrics": {
            "leadRelevance": share(sum(by_domain[d]["matchesProfile"] for d in kept), len(kept)),
            "opportunityPrecision": share(len(offered & worth), len(offered)),
            "opportunityRecall": share(len(offered & worth), len(worth)),
            "verifiedFactAccuracy": share(len(true), len(verified)),
            "verifiedEventIsCurrent": share(len(current_right), len(current)),
            "evidenceCoverage": share(sum(bool(sources.get(c.id)) for c in claims), len(claims)),
            "duplicateLeads": share(len(leads) - len({d for _s, d in leads}), len(leads)),
        },
        "mistakes": mistakes,
        "scores": sorted([d, tier, float(score)] for d, tier, score in found),
    }


def measure_search(engine, settings, index):
    """The real embedding models and Qdrant on 500 passages, one search after the other."""
    topics = ["cloud", "payments", "stock", "patients", "parcels", "reports", "tests", "security", "staff", "energy"]
    with tenant_session(engine, ORG) as session:
        document = t.KnowledgeDocument(
            organisation_id=ORG,
            title="Speed test",
            source_uri="speed",
            content_hash=uuid.uuid4().hex,
            permission_status="ALLOWED",
            status="APPROVED",
        )
        session.add(document)
        session.flush()
        for n in range(500):
            topic = topics[n % 10]
            text = (
                f"Part {n}. Our {topic} team rebuilds {topic} software for client number {n} and keeps it running. " * 6
            )
            session.add(
                t.KnowledgeChunk(
                    organisation_id=ORG,
                    document_id=document.id,
                    chunk_no=n + 1,
                    excerpt=text,
                    content_hash=uuid.uuid4().hex,
                    heading_path=[topic],
                    token_count=120,
                )
            )
        session.flush()
        session.add(t.IndexOutbox(organisation_id=ORG, document_id=document.id, operation="UPSERT"))
    started = time.perf_counter()
    while index.run_next():
        pass
    indexing = time.perf_counter() - started
    index.search(ORG, "warm up", 8)
    times = []
    for n in range(100):
        started = time.perf_counter()
        hits = index.search(ORG, f"who can rebuild {topics[n % 10]} software for client {n}", 8)
        times.append((time.perf_counter() - started) * 1000)
        if not hits:
            raise RuntimeError("the search found nothing")
    return {
        "passages": 500,
        "indexingSeconds": round(indexing, 1),
        "searches": len(times),
        "medianMs": round(statistics.median(times)),
        "p95Ms": round(statistics.quantiles(times, n=20)[-1]),
    }


CASES = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))


def main():
    settings, engine = prepare()
    index = KnowledgeIndex(engine, settings, Embedder(settings))
    parts = []
    for name in ("dev", "holdout"):
        cases = [c for c in CASES["cases"] if c["split"] == name]
        parts.append(run_part(engine, settings, index, name, cases))
    again = run_part(engine, settings, index, "dev", [c for c in CASES["cases"] if c["split"] == "dev"])
    report = {
        "measuredAt": datetime.now(UTC).isoformat(timespec="seconds"),
        "datasetVersion": CASES["version"],
        "labelledBy": CASES["labelledBy"],
        "model": "canned answers (no model was called)",
        "promptVersions": sorted({a.prompt_version for a in all_agents().values()}),
        "machine": f"{platform.machine()}, {os.cpu_count()} processors",
        "costUsd": 0,
        "parts": parts,
        "sameInputSameScore": again["scores"] == parts[0]["scores"],
        "search": measure_search(engine, settings, index),
    }
    (HERE / "result.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for part in parts:
        print(
            f"\n{part['part']}: {part['cases']} cases, {part['status']}, {part['seconds']} s, {part['toolCalls']} calls"
        )
        for metric, m in part["metrics"].items():
            text = "none" if m["share"] is None else f"{m['share']:.0%} ({m['low']:.0%} to {m['high']:.0%})"
            print(f"  {metric:24} {m['count']} of {m['of']}: {text}")
        for mistake in part["mistakes"]:
            print(f"  - {mistake}")
    print("\nsame input, same score:", report["sameInputSameScore"], "\nsearch:", report["search"])


if __name__ == "__main__":
    main()
