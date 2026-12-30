"""The policy gateway. Every tool call an agent makes passes through `Gateway.call`.

A call goes ahead only if the agent, the organisation, the request, the run mode, the budget and the address
all permit it. Every refusal is recorded, and evidence IDs are created here, never by a model.
"""

import hashlib
import json
import logging
import time
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, and_, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import tracing
from app.agents.registry import get_agent
from app.config import Settings
from app.db import tenant_session
from app.models.tables import (
    AgentExecution,
    AgentRegistryEntry,
    AgentTask,
    AgentToolCall,
    AuditLog,
    Evidence,
    KnowledgeDocument,
)
from app.plugins.mcp_source import McpSource
from app.plugins.service import in_use
from app.schemas.contracts import ApiModel, RunMode, pydantic_details
from app.tools.contracts import (
    TOOLS,
    Adapter,
    AdapterResult,
    FetchWebpageArgs,
    Source,
    TaskContext,
    ToolError,
    ToolErrorBody,
    ToolResult,
)
from app.tools.url_policy import Resolver, UrlRefused, check_url, site_of, system_resolver

log = logging.getLogger("onduai.gateway")
MAX_EXCERPT = 2000


class Gateway:
    def __init__(
        self, engine: Engine, settings: Settings, adapters: Iterable[Adapter], resolver: Resolver = system_resolver
    ):
        self._engine = engine
        self._settings = settings
        self._resolver = resolver
        self._adapters: dict[tuple[RunMode, str], Adapter] = {}
        for adapter in adapters:
            for tool in adapter.tools:
                if tool not in TOOLS:
                    raise ValueError(f"{adapter.name} offers unknown tool {tool}")
                for mode in adapter.modes:
                    if (mode, tool) in self._adapters:
                        raise ValueError(f"two adapters offer {tool} in {mode} mode")
                    self._adapters[mode, tool] = adapter

    def call(self, ctx: TaskContext, tool: str, raw_args: dict[str, Any]) -> ToolResult:
        name = tool if tool in TOOLS else "unknown"  # a model can invent any name
        with tracing.span(
            f"tool {name}", ctx.execution_id, parent=uuid.UUID(ctx.trace_id), agent=ctx.agent_code
        ) as span:
            result = self._call(ctx, tool, raw_args)
            if result.error:
                tracing.fail(span, result.error.code)
            return result

    def _call(self, ctx: TaskContext, tool: str, raw_args: dict[str, Any]) -> ToolResult:
        started = time.monotonic()
        request_hash = _hash(json.dumps(raw_args, sort_keys=True, default=str))
        try:
            plugins = self._plugins(ctx, tool)
            adapter, args = self._authorise(ctx, tool, raw_args, plugins)
        except ToolError as error:
            self._record(ctx, tool, request_hash, "DENIED", started, error)
            return _failure(error)
        try:
            data, evidence_ids = self._store(ctx, adapter, adapter.run(ctx, tool, args))
            for plugin in plugins if tool != "fetch_webpage" else []:
                if plugin is not adapter and isinstance(data, list):
                    more, more_ids = self._ask_plugin(ctx, plugin, tool, args)
                    data, evidence_ids = data + more, list(dict.fromkeys(evidence_ids + more_ids))
        except ToolError as error:
            self._record(ctx, tool, request_hash, "FAILED", started, error)
            return _failure(error)
        except Exception:
            log.exception("tool failed", extra={"trace_id": ctx.trace_id, "tool": tool})
            failure = ToolError("INTERNAL_ERROR", "The tool failed unexpectedly")
            self._record(ctx, tool, request_hash, "FAILED", started, failure)
            return _failure(failure)
        self._record(ctx, tool, request_hash, "SUCCEEDED", started, None)
        return ToolResult(ok=True, data=data, evidence_ids=evidence_ids, error=None)

    def available(self, mode: RunMode) -> frozenset[str]:
        return frozenset(tool for adapter_mode, tool in self._adapters if adapter_mode is mode)

    # --- Plugins ------------------------------------------------------------------------------

    def _plugins(self, ctx: TaskContext, tool: str) -> list[McpSource]:
        """Sources that were on when the run was requested, are still on now, and have not changed."""
        with tenant_session(self._engine, ctx.organisation_id) as session:
            run = session.get(AgentExecution, ctx.execution_id)
            frozen = {(p["name"], p["digest"]) for p in (run.snapshot.get("plugins", []) if run else [])}
            if not frozen:
                return []
            on = [i for i in in_use(session, self._settings, "TOOL") if (i.name, i.digest) in frozen]
        sources = [McpSource(i) for i in on]
        return [s for s in sources if tool in s.tools and ctx.mode in s.modes]

    def _ask_plugin(
        self, ctx: TaskContext, plugin: McpSource, tool: str, args: ApiModel
    ) -> tuple[list[Any], list[uuid.UUID]]:
        """A plugin that fails costs its own results only. The answer of the first source stays."""
        started, label = time.monotonic(), f"{plugin.name}:{tool}"
        request_hash = _hash(args.model_dump_json())
        try:
            data, evidence_ids = self._store(ctx, plugin, plugin.run(ctx, tool, args))
        except ToolError as error:
            log.warning("plugin failed: %s: %s", label, error.message)
            self._record(ctx, label, request_hash, "FAILED", started, error)
            return [], []
        self._record(ctx, label, request_hash, "SUCCEEDED", started, None)
        return data, evidence_ids

    # --- Permission ---------------------------------------------------------------------------

    def _authorise(
        self, ctx: TaskContext, tool: str, raw_args: dict[str, Any], plugins: list[McpSource]
    ) -> tuple[Adapter, ApiModel]:
        agent = get_agent(ctx.agent_code)
        if tool not in TOOLS or tool not in agent.max_tools:
            raise ToolError("POLICY_DENIED", "This agent may not use this tool")
        if tool not in ctx.constraints.allowed_tools:
            raise ToolError("POLICY_DENIED", "This task may not use this tool")
        if ctx.mode is not RunMode(self._settings.data_mode.upper()):
            raise ToolError("POLICY_DENIED", "The server is not in this run mode")
        if datetime.now(UTC) >= ctx.constraints.deadline_at:
            raise ToolError("TIMEOUT", "The task deadline has passed")
        try:
            args = TOOLS[tool][0].model_validate(raw_args)
        except ValidationError as exc:
            fields = ", ".join(d["field"] for d in pydantic_details(exc))
            raise ToolError("VALIDATION_ERROR", f"Invalid arguments: {fields}") from exc
        adapter: Adapter | None = self._adapters.get((ctx.mode, tool))
        if isinstance(args, FetchWebpageArgs):  # a page is read from the source whose site it is on
            adapter = next((p for p in plugins if _on_site(args.url, p.allowed_domains)), adapter)
        elif adapter is None and plugins:
            adapter = plugins[0]
        if adapter is None:
            raise ToolError("SOURCE_UNAVAILABLE", "No source is set up for this tool")
        if isinstance(args, FetchWebpageArgs):
            args = args.model_copy(update={"url": self._checked_address(ctx, adapter, args.url)})
        self._reserve(ctx, tool)
        return adapter, args

    def _checked_address(self, ctx: TaskContext, adapter: Adapter, url: str) -> str:
        live = ctx.mode is RunMode.LIVE
        domains = self._settings.allowed_domains if live else adapter.allowed_domains
        resolver = self._resolver if live else None
        if live and adapter.reads_elsewhere:  # nothing is fetched from this machine, so its network is not at risk
            domains, resolver = domains | self._found_site(ctx, url), None
        try:
            return check_url(url, domains, resolver).canonical
        except UrlRefused as exc:
            raise ToolError("POLICY_DENIED", f"Address refused: {exc}") from exc

    def _found_site(self, ctx: TaskContext, url: str) -> frozenset[str]:
        """The site of this address, if a search of this organisation found it and nobody withdrew it."""
        site = site_of(url)
        with tenant_session(self._engine, ctx.organisation_id) as session:
            states = set(session.scalars(select(Evidence.permission_status).where(Evidence.publisher == site)))
        return frozenset({site}) if states == {"ALLOWED"} else frozenset()

    def _reserve(self, ctx: TaskContext, tool: str) -> None:
        """Take one call from the run's and the task's budgets, or neither. Row locks make this atomic."""
        run_limit = func.least(AgentExecution.budget["maxToolCalls"].as_integer(), self._settings.max_run_tool_calls)
        task_limit = min(ctx.constraints.max_tool_calls, self._settings.max_task_tool_calls)
        with tenant_session(self._engine, ctx.organisation_id) as session:
            self._check_state(session, ctx, tool)
            run = session.execute(
                update(AgentExecution)
                .where(AgentExecution.id == ctx.execution_id, AgentExecution.tool_calls_used < run_limit)
                .values(tool_calls_used=AgentExecution.tool_calls_used + 1)
                .returning(AgentExecution.id)
            ).first()
            if run is None:
                raise ToolError("BUDGET_EXCEEDED", "The run has no tool calls left")
            task = session.execute(
                update(AgentTask)
                .where(AgentTask.id == ctx.task_id, AgentTask.tool_calls_used < task_limit)
                .values(tool_calls_used=AgentTask.tool_calls_used + 1)
                .returning(AgentTask.id)
            ).first()
            if task is None:
                raise ToolError("BUDGET_EXCEEDED", "The task has no tool calls left")  # rolls back the run's count

    @staticmethod
    def _check_state(session: Session, ctx: TaskContext, tool: str) -> None:
        row = session.execute(
            select(AgentExecution, AgentTask)
            .join(AgentTask, and_(AgentTask.execution_id == AgentExecution.id, AgentTask.id == ctx.task_id))
            .where(AgentExecution.id == ctx.execution_id)
            .with_for_update(of=AgentExecution)
        ).first()
        if row is None:
            raise ToolError("POLICY_DENIED", "The run was not found")
        execution, task = row
        if execution.cancel_requested_at is not None or execution.status == "CANCELLED":
            raise ToolError("CANCELLED", "The run was cancelled")
        if execution.status != "RUNNING" or task.status != "RUNNING":
            raise ToolError("POLICY_DENIED", "The task is not running")
        if execution.mode != ctx.mode or task.agent_code != ctx.agent_code:
            raise ToolError("POLICY_DENIED", "The task does not match its record")
        agent = get_agent(ctx.agent_code)
        entry = session.scalars(
            select(AgentRegistryEntry).where(
                AgentRegistryEntry.agent_code == agent.code,
                AgentRegistryEntry.prompt_version == agent.prompt_version,
            )
        ).first()
        if entry is None or not entry.enabled or tool not in entry.tool_allowlist:
            raise ToolError("POLICY_DENIED", "The organisation has not enabled this tool for this agent")

    # --- Evidence and records --------------------------------------------------------------------

    def _store(self, ctx: TaskContext, adapter: Adapter, result: AdapterResult) -> tuple[Any, list[uuid.UUID]]:
        ids: dict[str, uuid.UUID] = {}
        with tenant_session(self._engine, ctx.organisation_id) as session:
            # One fixed order, so parallel calls that save the same pages cannot deadlock.
            for source in sorted(result.sources, key=lambda s: (s.uri, s.content_hash)):
                evidence_id = _save_evidence(session, ctx.organisation_id, adapter.name, source)
                if evidence_id is not None:
                    ids[source.key] = evidence_id
        if result.sources and not ids:
            raise ToolError("POLICY_DENIED", "This source is no longer permitted")
        kept = [ids[s.key] for s in result.sources if s.key in ids]
        return _link(result.data, ids), list(dict.fromkeys(kept + result.evidence_ids))

    def _record(
        self, ctx: TaskContext, tool: str, request_hash: str, status: str, started: float, error: ToolError | None
    ) -> None:
        with tenant_session(self._engine, ctx.organisation_id) as session:
            task = session.get(AgentTask, ctx.task_id)
            known = task is not None and task.execution_id == ctx.execution_id
            if task is not None and known:
                session.add(
                    AgentToolCall(
                        organisation_id=ctx.organisation_id,
                        task_id=task.id,
                        tool_name=tool[:100],
                        attempt=task.attempt,
                        request_hash=request_hash,
                        status=status,
                        latency_ms=int((time.monotonic() - started) * 1000),
                        error_code=error.code if error else None,
                    )
                )
            session.add(
                AuditLog(
                    organisation_id=ctx.organisation_id,
                    actor_id=ctx.user_id,
                    execution_id=ctx.execution_id if known else None,
                    action="TOOL_CALL",
                    entity_type="agent_task",
                    entity_id=ctx.task_id,
                    decision="DENY" if status == "DENIED" else "ALLOW",
                    trace_id=ctx.trace_id,
                    details={
                        "agent": ctx.agent_code,
                        "tool": tool[:100],
                        "status": status,
                        "requestHash": request_hash,
                        "reason": error.message if error else None,
                    },
                )
            )


def _on_site(url: str, domains: frozenset[str]) -> bool:
    try:
        check_url(url, domains, None)
    except UrlRefused:
        return False
    return True


def _save_evidence(session: Session, organisation_id: uuid.UUID, adapter: str, source: Source) -> uuid.UUID | None:
    """Return the evidence ID, or None if this page was withdrawn, even if its content has changed since."""
    withdrawn = select(Evidence.id).where(Evidence.canonical_uri == source.uri, Evidence.permission_status != "ALLOWED")
    if session.scalars(withdrawn.limit(1)).first() is not None:
        return None
    if source.document_id is not None:  # it may have been withdrawn since the search read it
        usable = select(KnowledgeDocument.id).where(
            KnowledgeDocument.id == source.document_id,
            KnowledgeDocument.status == "APPROVED",
            KnowledgeDocument.permission_status == "ALLOWED",
        )
        if session.scalars(usable.with_for_update(read=True)).first() is None:
            return None
    now = datetime.now(UTC)
    statement = insert(Evidence).values(
        organisation_id=organisation_id,
        source_uri=source.uri,
        canonical_uri=source.uri,
        title=source.title,
        publisher=source.publisher,
        source_type=source.source_type,
        source_adapter=adapter,
        published_at=source.published_at,
        retrieved_at=now,
        excerpt=source.excerpt[:MAX_EXCERPT],
        content_hash=source.content_hash,
        permission_status="ALLOWED",
        document_id=source.document_id,
    )
    # The same page with the same content is one record.
    return session.execute(
        statement.on_conflict_do_update(
            index_elements=["organisation_id", "canonical_uri", "content_hash"], set_={"retrieved_at": now}
        ).returning(Evidence.id)
    ).scalar_one()


def _link(value: Any, ids: dict[str, uuid.UUID]) -> Any:
    if isinstance(value, list):
        withdrawn = [v for v in value if isinstance(v, dict) and "source" in v and v["source"] not in ids]
        return [_link(v, ids) for v in value if v not in withdrawn]
    if isinstance(value, dict):
        linked = {k: _link(v, ids) for k, v in value.items() if k != "source"}
        if "source" in value:
            linked["evidenceId"] = str(ids[value["source"]])
        return linked
    return value


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _failure(error: ToolError) -> ToolResult:
    body = ToolErrorBody(code=error.code, message=error.message, retryable=error.retryable)
    return ToolResult(ok=False, data=None, evidence_ids=[], error=body)
