"""Create campaigns and request runs. Everything a run needs is approved and frozen here."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.auth.access import Actor
from app.config import Settings
from app.models import tables as t
from app.orchestration.store import add_event, lock_run, release_next
from app.plugins.service import agent_pack, in_use, stamp
from app.services.model_settings import effective, refuse_unready
from app.tools.fixtures.adapter import FixtureAdapter

FINISHED = frozenset({"COMPLETED", "PARTIAL", "FAILED", "CANCELLED"})
KEYS = uuid.UUID("5b3f7a52-2f3c-4c56-9a0e-3d5c1a7e0b11")


def create_campaign(session: Session, actor: Actor, key: str, values: dict[str, Any]) -> t.Campaign:
    """The ID comes from the idempotency key, so sending the same request twice creates one campaign."""
    campaign_id = uuid.uuid5(KEYS, f"{actor.organisation_id}:campaign:{key}")
    versions: tuple[tuple[Any, str], ...] = (
        (t.CustomerProfile, "icp_id"),
        (t.CapabilityVersion, "capability_version_id"),
        (t.ScoringConfig, "scoring_config_id"),
    )
    for table, column in versions:
        row = session.get(table, values[column])
        if row is None:
            raise ApiError(404, "The profile, capability version or scoring settings were not found")
        if row.status != "APPROVED":
            raise ApiError(409, "The profile, capability version and scoring settings must be approved first")
    created = session.execute(
        insert(t.Campaign)
        .values(
            id=campaign_id, organisation_id=actor.organisation_id, created_by=actor.user_id, status="ACTIVE", **values
        )
        .on_conflict_do_nothing()
        .returning(t.Campaign.id)
    ).first()
    campaign = session.get_one(t.Campaign, campaign_id)
    if created is None and any(getattr(campaign, name) != value for name, value in values.items()):
        raise ApiError(409, "This Idempotency-Key was used for a different request")
    return campaign


def request_run(
    session: Session,
    actor: Actor,
    settings: Settings,
    key: str,
    campaign_id: uuid.UUID,
    body: dict[str, Any],
    comparison_id: uuid.UUID | None = None,
    after: t.AgentExecution | None = None,
) -> t.AgentExecution:
    """`after` is an earlier run of the same comparison. This one waits until that one has ended."""
    settings = effective(session, settings)
    now = datetime.now(UTC)
    digest = hashlib.sha256(json.dumps([str(campaign_id), body], sort_keys=True).encode()).hexdigest()
    campaign = session.scalars(
        select(t.Campaign).where(t.Campaign.id == campaign_id).with_for_update()  # makes equal keys wait in line
    ).first()
    if campaign is None:
        raise ApiError(404, "The campaign was not found")
    earlier = session.scalars(select(t.AgentExecution).where(t.AgentExecution.idempotency_key == key)).first()
    if earlier is not None:
        if earlier.request_hash != digest:
            raise ApiError(409, "This Idempotency-Key was used for a different request")
        return earlier
    profile = session.get_one(t.CustomerProfile, campaign.icp_id)
    services = session.get_one(t.CapabilityVersion, campaign.capability_version_id)
    scoring = session.get_one(t.ScoringConfig, campaign.scoring_config_id)
    if campaign.status != "ACTIVE" or profile.status != "APPROVED" or services.status != "APPROVED":
        raise ApiError(409, "The campaign, its customer profile and its services must be approved and active")
    allowed = min(campaign.limits["maxCompanies"], settings.max_companies)
    wanted = body["maxCompanies"] if body["maxCompanies"] is not None else allowed
    if wanted > allowed:
        raise ApiError(422, f"maxCompanies must be at most {allowed}")
    refuse_unready(settings)
    fixture = body["mode"] == "FIXTURE"
    pack = agent_pack(session, settings) if body["agentMode"] == "BMAD" else None
    if body["agentMode"] == "BMAD" and pack is None:
        raise ApiError(409, "BMAD mode needs an agent pack. An admin can turn one on in Settings")
    # Sample data has a fixed date, so it does not go stale as real time passes.
    as_of = after.snapshot["asOf"] if after else (FixtureAdapter().as_of_time if fixture else now).isoformat()
    run = t.AgentExecution(
        organisation_id=actor.organisation_id,
        campaign_id=campaign.id,
        requested_by=actor.user_id,
        idempotency_key=key,
        request_hash=digest,
        mode=body["mode"],
        agent_mode=body["agentMode"],
        comparison_id=comparison_id,
        budget={
            "maxToolCalls": settings.max_run_tool_calls,
            "maxTokens": settings.run_tokens,
            "maxCostUsd": settings.max_run_cost_usd,
        },
        snapshot={
            "campaignId": str(campaign.id),
            "objective": campaign.objective,
            "icpId": str(profile.id),
            "profile": profile.profile,
            "capabilityVersionId": str(services.id),
            "scoringConfigId": str(scoring.id),
            "maxCompanies": wanted,
            "maxSignalDays": scoring.recency["defaultDays"],
            "asOf": as_of,
            "modelId": settings.model_id,
            "modelSettingsId": settings.model_settings_id,
            "picked": body.get("picked", []),  # companies a person chose from a search
            "optionalAgents": sorted(set(body.get("enabledOptionalAgents", []))),
            "agentPack": stamp(pack) if pack else None,
            "plugins": [stamp(p) for p in in_use(session, settings, "TOOL")],
        },
    )
    session.add(run)
    session.flush()
    task = t.AgentTask(organisation_id=actor.organisation_id, execution_id=run.id, agent_code="AG-001", input={})
    session.add(task)
    session.flush()
    # The first run's end brings this time forward. A day is only the safety net.
    ready = now + timedelta(days=1) if after else now
    session.add(t.Job(organisation_id=actor.organisation_id, task_id=task.id, run_after=ready))
    session.flush()
    return run


def request_comparison(
    session: Session, actor: Actor, settings: Settings, key: str, campaign_id: uuid.UUID, body: dict[str, Any]
) -> uuid.UUID:
    """The same campaign once in each mode, one after the other.

    They do not run together: both write the same companies and signals, and each would slow the other down.
    """
    comparison_id = uuid.uuid5(KEYS, f"{actor.organisation_id}:comparison:{key}")
    first: t.AgentExecution | None = None
    for mode in ("NATIVE", "BMAD"):
        request = body | {"agentMode": mode}
        run = request_run(session, actor, settings, f"{key}:{mode}", campaign_id, request, comparison_id, first)
        first = first or run
    return comparison_id


def cancel_run(session: Session, run_id: uuid.UUID) -> t.AgentExecution:
    if session.get(t.AgentExecution, run_id) is None:
        raise ApiError(404, "The run was not found")
    run = lock_run(session, run_id)
    if run.status in FINISHED or run.cancel_requested_at is not None:
        return run
    if run.snapshot.get("kind") == "WATCH" and run.status == "QUEUED":
        raise ApiError(409, "Stop watching the company instead")
    run.cancel_requested_at = datetime.now(UTC)
    if run.status == "QUEUED":  # no worker has started it, so it ends here
        run.status, run.finished_at = "CANCELLED", run.cancel_requested_at
        session.execute(update(t.AgentTask).where(t.AgentTask.execution_id == run.id).values(status="CANCELLED"))
        add_event(session, run, "RUN_FINISHED", "CANCELLED", "The run was cancelled before it started")
        release_next(session, run)
    else:
        add_event(session, run, "PROGRESS", run.status, "Cancelling: no new step will start")
    return run
