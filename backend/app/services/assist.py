"""Queue a run with one agent. It uses the same queue, limits, budget and records as a campaign run."""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.auth.access import Actor
from app.config import Settings
from app.models import tables as t
from app.plugins.service import in_use, stamp
from app.schemas.contracts import RunMode
from app.services.locks import lock
from app.services.model_settings import effective, refuse_unready
from app.tools.fixtures.adapter import FixtureAdapter

AGENTS = {
    "FIND": "AG-004",
    "DRAFT_SERVICES": "AG-002",
    "DRAFT_PROFILE": "AG-003",
    "DRAFT_OUTREACH": "AG-012",
    "WATCH": "AG-013",
    "LEARN": "AG-014",
    "REVIEW_DRAFT": "AG-015",
}


def request_assist(
    session: Session,
    actor: Actor,
    settings: Settings,
    key: str,
    kind: str,
    request: dict[str, Any],
    **more: Any,
) -> t.AgentExecution:
    """A person asks. The same key and request give the same run again."""
    mode = RunMode(settings.data_mode.upper())
    return queue_assist(
        session,
        settings,
        organisation_id=actor.organisation_id,
        requested_by=actor.user_id,
        key=f"{kind}:{key}",
        kind=kind,
        request=request,
        mode=mode,
        as_of=FixtureAdapter().as_of_time if mode is RunMode.FIXTURE else datetime.now(UTC),
        more=more,
    )


def queue_assist(
    session: Session,
    settings: Settings,
    *,
    organisation_id: uuid.UUID,
    requested_by: uuid.UUID,
    key: str,
    kind: str,
    request: dict[str, Any],
    mode: RunMode,
    as_of: datetime,
    run_after: datetime | None = None,
    more: dict[str, Any] | None = None,
) -> t.AgentExecution:
    digest = hashlib.sha256(json.dumps([kind, request, more or {}], sort_keys=True).encode()).hexdigest()
    settings = effective(session, settings)
    lock(session, organisation_id, f"run:{key}")
    earlier = session.scalars(select(t.AgentExecution).where(t.AgentExecution.idempotency_key == key)).first()
    if earlier is not None:
        if earlier.request_hash != digest:
            raise ApiError(409, "This Idempotency-Key was used for a different request")
        return earlier
    if run_after is None:  # a later check waits; it says so itself if the model is not ready then
        refuse_unready(settings)
    run = t.AgentExecution(
        organisation_id=organisation_id,
        requested_by=requested_by,
        idempotency_key=key,
        request_hash=digest,
        mode=mode.value,
        budget={
            "maxToolCalls": settings.max_run_tool_calls,
            "maxTokens": settings.run_tokens,
            "maxCostUsd": settings.max_run_cost_usd,
        },
        snapshot={
            "kind": kind,
            "input": request,
            "capabilityVersionId": request.get("capabilityVersionId"),
            "asOf": as_of.isoformat(),
            "modelId": settings.model_id,
            "modelSettingsId": settings.model_settings_id,
            "agentPack": None,
            "plugins": [stamp(p) for p in in_use(session, settings, "TOOL")],
        }
        | (more or {}),
    )
    session.add(run)
    session.flush()
    task = t.AgentTask(
        organisation_id=organisation_id,
        execution_id=run.id,
        agent_code=AGENTS[kind],
        branch_key=str(request["companyIds"][0]) if kind == "WATCH" else "",
        input={},
    )
    session.add(task)
    session.flush()
    session.add(t.Job(organisation_id=organisation_id, task_id=task.id, run_after=run_after or datetime.now(UTC)))
    session.flush()
    return run


def result(kind: str, request: dict[str, Any], tasks: list[t.AgentTask]) -> tuple[uuid.UUID | None, list[str]]:
    """What to open after the run, and the agent's own remarks. Nothing here changes any setting."""
    if kind == "RESCORE":  # no agent took part
        return uuid.UUID(request["opportunityId"]), []
    task = next((k for k in tasks if k.agent_code == AGENTS[kind]), None)
    out = (task.output or {}) if task else {}
    if task is None or not out:
        return None, []
    if kind == "FIND":
        return task.execution_id, [f"{len(out['companies'])} companies and {len(out['others'])} other pages were found"]
    if kind == "DRAFT_SERVICES":
        return (uuid.uuid5(task.id, "services") if out["capabilities"] else None), out["gaps"]
    if kind == "DRAFT_PROFILE":
        return uuid.uuid5(task.id, "profile"), [out["rationale"], *out["clarifications"]]
    if kind == "DRAFT_OUTREACH":
        return uuid.uuid5(task.id, "draft"), [*out["discoveryQuestions"], out["nextAction"]]
    if kind == "WATCH":
        return uuid.UUID(request["companyIds"][0]), [c["description"] for c in out["changes"]]
    if kind == "REVIEW_DRAFT":
        return uuid.UUID(request["resourceId"]), [f"Advice: {out['recommendation'].lower()}", *out["reasons"]]
    ideas = [f"Suggestion: {p['description']}. Risk: {p['risk']}" for p in out["proposals"]]
    return uuid.UUID(request["campaignId"]), [*out["findings"], *ideas]
