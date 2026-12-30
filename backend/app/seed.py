"""Demo organisation and approved fictional settings. Safe to run again: existing rows are left alone.

Run with the owner's MIGRATION_DATABASE_URL. In live mode it adds only an empty organisation, and only with
LOCAL_LIVE_SIGN_IN.
"""

import os
import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.agents.registry import all_agents
from app.models import tables as t
from app.services.scoring import DEFAULT_WEIGHTS

SPACE = uuid.UUID("0d5b9f6e-7a53-4a52-9a53-0a1d00000000")
RECENCY = {"defaultDays": 90, "tenderMustBeOpen": True}
ANCHORS = {
    "SERVICE_MATCH": ["No approved service match", "Plausible indirect match", "Direct documented capability"],
    "SIGNAL_STRENGTH": [
        "No relevant signal",
        "One relevant indirect verified signal",
        "Explicit procurement or several strong events",
    ],
    "ICP_MATCH": ["Excluded or poor fit", "Meets some major criteria", "All required criteria met"],
    "URGENCY": [
        "Stale or no timing",
        "Relevant recent event, timing unclear",
        "Explicit active deadline or initiative",
    ],
    "CONTACT_ACCESS": [
        "No safe role or channel",
        "Relevant role identified",
        "Current professional and authorised channel",
    ],
    "EVIDENCE_QUALITY": [
        "Unsupported or contradicted",
        "Limited but relevant support",
        "Primary evidence, corroborated",
    ],
}
CAPABILITIES = [
    (
        "cloud-engineering",
        "Fictional cloud engineering",
        "Moves applications to cloud platforms and containers.",
        ["Retail technology", "Logistics"],
        ["Kubernetes", "AWS"],
        ["Slow releases", "Growing traffic"],
    ),
    (
        "app-modernisation",
        "Fictional application modernisation",
        "Rebuilds older business applications in stages.",
        ["Banking", "Healthcare"],
        ["Java", "Python"],
        ["Ageing applications", "High maintenance cost"],
    ),
    (
        "data-engineering",
        "Fictional data engineering",
        "Builds data pipelines and real-time reporting.",
        ["Retail technology"],
        ["Kafka", "PostgreSQL"],
        ["Late reports", "Scattered data"],
    ),
]
PROFILE = {
    "industries": ["Retail technology", "Banking", "Healthcare", "Logistics"],
    "geographies": ["India", "Singapore"],
    "minEmployees": 100,
    "maxEmployees": None,
    "technologies": [],
    "businessChallenges": ["Moving to the cloud"],
    "buyingSignalTypes": ["HIRING", "EXPANSION", "PROCUREMENT", "TRANSFORMATION"],
    "exclusions": ["Gaming"],
}


def fixed_id(name: str) -> uuid.UUID:
    return uuid.uuid5(SPACE, name)


def add(session: Session, table: type[t.Base], **values: object) -> None:
    session.execute(insert(table).values(**values).on_conflict_do_nothing())


def _base(session: Session, slug: str, name: str, mode: str, space: str) -> uuid.UUID:
    """An organisation with its three users, the agents and the score weights."""
    org, admin = fixed_id(f"{space}org"), fixed_id(f"{space}user:admin")
    add(session, t.Organisation, id=org, slug=slug, name=name, mode=mode, policy_version="v1")
    for role in ("ADMIN", "SALES", "VIEWER"):
        add(
            session,
            t.User,
            id=fixed_id(f"{space}user:{role.lower()}"),
            organisation_id=org,
            oidc_subject=f"{slug}|{role.lower()}",
            display_name=f"{'Demo' if mode == 'FIXTURE' else 'Local'} {role.title()}",
            role=role,
        )
    for agent in all_agents().values():
        add(
            session,
            t.AgentRegistryEntry,
            id=fixed_id(f"{space}agent:{agent.code}:{agent.prompt_version}"),
            organisation_id=org,
            agent_code=agent.code,
            prompt_version=agent.prompt_version,
            schema_version=agent.schema_version,
            tool_allowlist=sorted(agent.max_tools),
            enabled=True,
        )
    add(
        session,
        t.ScoringConfig,
        id=fixed_id(f"{space}scoring:1"),
        organisation_id=org,
        version_no=1,
        weights={k.value: v for k, v in DEFAULT_WEIGHTS.items()},
        anchors=ANCHORS,
        recency=RECENCY,
        status="APPROVED",
        approved_by=admin,
    )
    return org


def seed_live(session: Session) -> uuid.UUID:
    """An empty organisation for real data on one person's computer. It holds no invented service or company."""
    return _base(session, "local-live", "My organisation", "LIVE", "live:")


def seed(session: Session) -> uuid.UUID:
    org, admin = _base(session, "demo", "Demo organisation (fictional)", "FIXTURE", ""), fixed_id("user:admin")
    now = datetime.now(UTC)
    add(
        session,
        t.CustomerProfile,
        id=fixed_id("icp:1"),
        organisation_id=org,
        version_no=1,
        name="Demo ideal customer",
        profile=PROFILE,
        status="APPROVED",
        approved_by=admin,
        approved_at=now,
    )

    version = fixed_id("capabilities:1")
    if session.scalar(select(t.CapabilityVersion.id).where(t.CapabilityVersion.id == version)) is None:
        add(session, t.CapabilityVersion, id=version, organisation_id=org, version_no=1, status="DRAFT")
        for key, name, description, industries, technologies, problems in CAPABILITIES:
            capability, evidence = fixed_id(f"capability:{key}"), fixed_id(f"evidence:capability:{key}")
            uri = f"fixture://capabilities/{key}"
            add(
                session,
                t.Evidence,
                id=evidence,
                organisation_id=org,
                source_uri=uri,
                canonical_uri=uri,
                title=name,
                source_type="INTERNAL_DOCUMENT",
                source_adapter="fixture",
                retrieved_at=now,
                excerpt=description,
                content_hash=key,
                permission_status="ALLOWED",
            )
            add(
                session,
                t.Capability,
                id=capability,
                organisation_id=org,
                capability_version_id=version,
                service_key=key,
                name=name,
                description=description,
                industries=industries,
                technologies=technologies,
                problems=problems,
            )
            add(session, t.CapabilityEvidence, organisation_id=org, capability_id=capability, evidence_id=evidence)
        row = session.get_one(t.CapabilityVersion, version)
        row.status, row.approved_by, row.approved_at = "APPROVED", admin, now
    return org


def main() -> None:
    live = os.environ.get("DATA_MODE", "fixture") != "fixture"
    if live and os.environ.get("LOCAL_LIVE_SIGN_IN", "").lower() not in ("1", "true"):
        print("Live data with your own sign-in: no demo users added")
        return
    with Session(create_engine(os.environ["MIGRATION_DATABASE_URL"])) as session, session.begin():
        print(f"Organisation ready: {seed_live(session) if live else seed(session)}")


if __name__ == "__main__":
    main()
