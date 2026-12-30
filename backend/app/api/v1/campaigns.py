"""Campaigns and their runs, including live progress."""

import json
import time
import uuid
from collections.abc import Iterator
from typing import Annotated, Any, Literal

from flask import Response, current_app, g, request
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import select

from app.api.errors import ApiError
from app.api.paging import PageQuery, idempotency_key, page
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import AgentMode, ApiModel, RunMode
from app.services.assist import result
from app.services.campaigns import FINISHED, cancel_run, create_campaign, request_comparison, request_run
from app.services.comparison import Comparison, compare

api = APIBlueprint("campaigns", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Campaigns")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
HEARTBEAT_SECONDS = 15
POLL_SECONDS = 0.5
STREAM_SECONDS = 1200


class CampaignLimits(ApiModel):
    max_companies: Annotated[int, Field(ge=1, le=100)] = 5


class NewCampaign(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    objective: Annotated[str, Field(min_length=1, max_length=2000)]
    icp_id: uuid.UUID
    capability_version_id: uuid.UUID
    scoring_config_id: uuid.UUID
    limits: CampaignLimits = CampaignLimits()


class CampaignOut(ApiModel):
    id: uuid.UUID
    name: str
    objective: str
    status: str
    icp_id: uuid.UUID
    capability_version_id: uuid.UUID
    scoring_config_id: uuid.UUID
    limits: CampaignLimits
    created_at: AwareDatetime


class CampaignPage(ApiModel):
    items: list[CampaignOut]
    next_cursor: str | None
    total: int


class CampaignQuery(PageQuery):
    status: Literal["DRAFT", "ACTIVE", "ARCHIVED"] | None = None


class CampaignPath(ApiModel):
    campaign_id: uuid.UUID


class CompareRequest(ApiModel):
    mode: RunMode
    max_companies: Annotated[int, Field(ge=1, le=100)] | None = None


class CompareAccepted(ApiModel):
    comparison_id: uuid.UUID
    status_url: str


class ComparisonPath(ApiModel):
    comparison_id: uuid.UUID


class RunRequest(CompareRequest):
    agent_mode: AgentMode = AgentMode.NATIVE
    enabled_optional_agents: list[Literal["AG-007", "AG-010"]] = []


class RunAccepted(ApiModel):
    execution_id: uuid.UUID
    status: str
    status_url: str
    stream_url: str


class RunPath(ApiModel):
    execution_id: uuid.UUID


class CancelRequest(ApiModel):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class TaskOut(ApiModel):
    id: uuid.UUID
    agent_id: str
    branch: str
    company: str | None
    status: str
    attempt: int
    tool_calls: int
    error: str | None


class Budget(ApiModel):
    tool_calls_used: int
    max_tool_calls: int
    tokens_used: int
    max_tokens: int
    cost_used_usd: float
    max_cost_usd: float


class PluginStamp(ApiModel):
    name: str
    version: str


class RunResult(ApiModel):
    """What a run with one agent made: `id` is the draft, list, profile or company it is about."""

    id: uuid.UUID | None
    notes: list[str]


class RunOut(ApiModel):
    id: uuid.UUID
    kind: Literal[
        "CAMPAIGN",
        "FIND",
        "DRAFT_SERVICES",
        "DRAFT_PROFILE",
        "DRAFT_OUTREACH",
        "WATCH",
        "LEARN",
        "REVIEW_DRAFT",
        "RESCORE",
    ]
    result: RunResult | None
    campaign_id: uuid.UUID | None
    status: str
    mode: RunMode
    agent_mode: AgentMode
    agent_pack: PluginStamp | None
    plugins: list[PluginStamp]
    comparison_id: uuid.UUID | None
    model_id: str
    cancel_requested: bool
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None
    details_deleted_at: AwareDatetime | None  # by the deletion of old data
    budget: Budget
    tasks: list[TaskOut]


class RunItem(ApiModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_name: str
    status: str
    mode: RunMode
    agent_mode: AgentMode
    comparison_id: uuid.UUID | None
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None


class RunPage(ApiModel):
    items: list[RunItem]
    next_cursor: str | None
    total: int


class RunQuery(PageQuery):
    campaign_id: uuid.UUID | None = None


def _campaign(row: t.Campaign) -> CampaignOut:
    return CampaignOut.model_validate({f: getattr(row, f) for f in CampaignOut.model_fields})


@api.post("/campaigns", summary="Create a campaign", responses={201: CampaignOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def create(body: NewCampaign):
    values = body.model_dump() | {"limits": body.limits.model_dump(by_alias=True)}
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        campaign = create_campaign(session, g.actor, idempotency_key(), values)
        return _campaign(campaign).model_dump(mode="json", by_alias=True), 201


@api.get("/campaigns", summary="List campaigns", responses={200: CampaignPage}, security=BEARER)
@require()
def campaigns(query: CampaignQuery):
    statement = select(t.Campaign)
    if query.status:
        statement = statement.where(t.Campaign.status == query.status)
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        rows, cursor, total = page(session, query, statement, t.Campaign.created_at, t.Campaign.id)
        items = [_campaign(r[0]) for r in rows]
    return CampaignPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


@api.get("/campaigns/<uuid:campaign_id>", summary="One campaign", responses={200: CampaignOut}, security=BEARER)
@require()
def campaign(path: CampaignPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = session.get(t.Campaign, path.campaign_id)
        if row is None:
            raise ApiError(404, "The campaign was not found")
        return _campaign(row).model_dump(mode="json", by_alias=True)


@api.get("/executions", summary="List runs", responses={200: RunPage}, security=BEARER)
@require()
def executions(query: RunQuery):
    statement = select(t.AgentExecution, t.Campaign.name).join(
        t.Campaign, t.Campaign.id == t.AgentExecution.campaign_id
    )
    if query.campaign_id:
        statement = statement.where(t.AgentExecution.campaign_id == query.campaign_id)
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        rows, cursor, total = page(session, query, statement, t.AgentExecution.created_at, t.AgentExecution.id)
        items = [
            RunItem(
                id=run.id,
                campaign_id=run.campaign_id,
                campaign_name=name,
                status=run.status,
                mode=RunMode(run.mode),
                agent_mode=AgentMode(run.agent_mode),
                comparison_id=run.comparison_id,
                created_at=run.created_at,
                started_at=run.started_at,
                finished_at=run.finished_at,
            )
            for run, name, *_page in rows
        ]
    return RunPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


@api.post("/campaigns/<uuid:campaign_id>/execute", summary="Start a run", responses={202: RunAccepted}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def execute(path: CampaignPath, body: RunRequest):
    services = current_app.extensions["onduai"]
    if body.mode.value.lower() != services.settings.data_mode:
        raise ApiError(403, "The server is not in this run mode")
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        run = request_run(
            session,
            g.actor,
            services.settings,
            idempotency_key(),
            path.campaign_id,
            body.model_dump(mode="json", by_alias=True),
        )
        url = f"/api/v1/executions/{run.id}"
        reply = RunAccepted(execution_id=run.id, status=run.status, status_url=url, stream_url=f"{url}/stream")
    return reply.model_dump(mode="json", by_alias=True), 202


@api.post(
    "/campaigns/<uuid:campaign_id>/compare",
    summary="Run a campaign in both modes",
    responses={202: CompareAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def start_comparison(path: CampaignPath, body: CompareRequest):
    services = current_app.extensions["onduai"]
    if body.mode.value.lower() != services.settings.data_mode:
        raise ApiError(403, "The server is not in this run mode")
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        wanted = body.model_dump(mode="json", by_alias=True)
        comparison_id = request_comparison(
            session, g.actor, services.settings, idempotency_key(), path.campaign_id, wanted
        )
    reply = CompareAccepted(comparison_id=comparison_id, status_url=f"/api/v1/comparisons/{comparison_id}")
    return reply.model_dump(mode="json", by_alias=True), 202


@api.get(
    "/comparisons/<uuid:comparison_id>", summary="Both modes side by side", responses={200: Comparison}, security=BEARER
)
@require()
def comparison(path: ComparisonPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        found = compare(session, path.comparison_id)
    if found is None:
        raise ApiError(404, "The comparison was not found")
    return found.model_dump(mode="json", by_alias=True)


@api.get("/executions/<uuid:execution_id>", summary="A run's state", responses={200: RunOut}, security=BEARER)
@require()
def execution(path: RunPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        run = session.get(t.AgentExecution, path.execution_id)
        if run is None:
            raise ApiError(404, "The run was not found")
        tasks = session.scalars(
            select(t.AgentTask)
            .where(t.AgentTask.execution_id == run.id)
            .order_by(t.AgentTask.created_at, t.AgentTask.id)
        )
        # The branch of a step for one company starts with the company's ID.
        names = session.execute(
            select(t.Company.id, t.Company.legal_name)
            .join(t.Lead, t.Lead.company_id == t.Company.id)
            .where(t.Lead.campaign_id == run.campaign_id)
        )
        companies = {str(company_id): name for company_id, name in names}
        return _run(run, list(tasks), companies).model_dump(mode="json", by_alias=True)


@api.post("/executions/<uuid:execution_id>/cancel", summary="Cancel a run", responses={202: RunOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def cancel(path: RunPath, body: CancelRequest):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        run = cancel_run(session, path.execution_id)
        session.add(
            t.AuditLog(
                organisation_id=g.actor.organisation_id,
                actor_id=g.actor.user_id,
                execution_id=run.id,
                action="CANCEL_RUN",
                entity_type="agent_execution",
                entity_id=run.id,
                decision="ALLOW",
                trace_id=g.trace_id,
                details={"reason": body.reason},
            )
        )
        return _run(run, []).model_dump(mode="json", by_alias=True), 202


@api.get("/executions/<uuid:execution_id>/stream", summary="Live progress (server-sent events)", security=BEARER)
@require()
def stream(path: RunPath):
    engine, organisation_id = current_app.extensions["onduai"].engine, g.actor.organisation_id
    given = request.headers.get("Last-Event-ID", "0")
    if not (given.isascii() and given.isdigit() and len(given) < 19):
        raise ApiError(422, "Last-Event-ID must be a number")
    with tenant_session(engine, organisation_id) as session:
        if session.get(t.AgentExecution, path.execution_id) is None:
            raise ApiError(404, "The run was not found")

    def events() -> Iterator[str]:
        last, quiet_since, ends = int(given), time.monotonic(), time.monotonic() + STREAM_SECONDS
        while time.monotonic() < ends:
            with tenant_session(engine, organisation_id) as session:
                # The state is read first: anything saved before the end is then in the list below.
                status = session.scalar(select(t.AgentExecution.status).where(t.AgentExecution.id == path.execution_id))
                rows = session.scalars(
                    select(t.ExecutionEvent)
                    .where(t.ExecutionEvent.execution_id == path.execution_id, t.ExecutionEvent.seq > last)
                    .order_by(t.ExecutionEvent.seq)
                ).all()
            for row in rows:
                last, quiet_since = row.seq, time.monotonic()
                yield f"id: {row.seq}\nevent: {row.event_type}\ndata: {json.dumps(row.payload)}\n\n"
            if status in FINISHED:
                return
            if time.monotonic() - quiet_since >= HEARTBEAT_SECONDS:
                quiet_since = time.monotonic()
                yield ": still running\n\n"
            time.sleep(POLL_SECONDS)

    return Response(events(), mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"})


def _stamp(saved: dict[str, str] | None) -> PluginStamp | None:
    return PluginStamp(name=saved["name"], version=saved["version"]) if saved else None


def _run(run: t.AgentExecution, tasks: list[t.AgentTask], companies: dict[str, str] | None = None) -> RunOut:
    def reason(task: t.AgentTask) -> str | None:
        errors: list[dict[str, Any]] = (task.error or {}).get("errors", [])
        return f"{errors[0]['code']}: {errors[0]['message']}" if errors else None

    kind = run.snapshot.get("kind", "CAMPAIGN")
    deleted = run.snapshot.get("detailsDeletedAt")
    has_result = kind != "CAMPAIGN" and run.finished_at and not deleted
    made = result(kind, run.snapshot["input"], tasks) if has_result else None
    return RunOut(
        id=run.id,
        kind=kind,
        result=RunResult(id=made[0], notes=made[1]) if made else None,
        campaign_id=run.campaign_id,
        status=run.status,
        mode=RunMode(run.mode),
        agent_mode=AgentMode(run.agent_mode),
        agent_pack=_stamp(run.snapshot.get("agentPack")),
        plugins=[PluginStamp(name=p["name"], version=p["version"]) for p in run.snapshot.get("plugins", [])],
        comparison_id=run.comparison_id,
        model_id=run.snapshot.get("modelId", ""),
        cancel_requested=run.cancel_requested_at is not None,
        started_at=run.started_at,
        finished_at=run.finished_at,
        details_deleted_at=deleted,
        budget=Budget(
            tool_calls_used=run.tool_calls_used,
            max_tool_calls=run.budget["maxToolCalls"],
            tokens_used=run.tokens_used,
            max_tokens=run.budget["maxTokens"],
            cost_used_usd=float(run.cost_used_usd),
            max_cost_usd=run.budget["maxCostUsd"],
        ),
        tasks=[
            TaskOut(
                id=k.id,
                agent_id=k.agent_code,
                branch=k.branch_key,
                company=(companies or {}).get(k.branch_key.partition(":")[0]),
                status=k.status,
                attempt=k.attempt,
                tool_calls=k.tool_calls_used,
                error=reason(k),
            )
            for k in tasks
        ],
    )
