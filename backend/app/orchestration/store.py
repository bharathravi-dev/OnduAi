"""Saved state of one run. Every write first proves that this worker still holds the job."""

import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, func, or_, select, update
from sqlalchemy.orm import Session

from app.agents.interrupt import Interrupted
from app.db import queue_session, tenant_session
from app.models.tables import AgentExecution, AgentTask, ExecutionEvent, Job
from app.schemas.contracts import AgentResponse

LEASE = timedelta(seconds=30)
Save = Callable[[Session, dict[str, Any], uuid.UUID], None]


class RunCancelled(Interrupted):
    pass


class LeaseLost(Interrupted):
    """Another worker has the job, or this one is shutting down. Nothing more may be written."""


@dataclass(frozen=True)
class Lease:
    organisation_id: uuid.UUID
    job_id: uuid.UUID
    task_id: uuid.UUID
    fence: int


def claim(engine: Engine, worker: str) -> Lease | None:
    """Take the oldest job that is ready, or whose worker stopped renewing it."""
    now = func.now()
    with queue_session(engine) as session:
        job = session.scalars(
            select(Job)
            .where(
                or_(
                    (Job.status == "READY") & (Job.run_after <= now),
                    (Job.status == "LEASED") & (Job.lease_expires_at < now),
                )
            )
            .order_by(Job.run_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if job is None:
            return None
        job.status, job.lease_owner = "LEASED", worker
        job.lease_expires_at = datetime.now(UTC) + LEASE
        job.fence_token += 1
        return Lease(job.organisation_id, job.id, job.task_id, job.fence_token)


def release_next(session: Session, run: AgentExecution) -> None:
    """A run of a comparison has ended, so the other one may start."""
    if run.comparison_id is None:
        return
    others = select(AgentTask.id).join(AgentExecution, AgentExecution.id == AgentTask.execution_id)
    others = others.where(AgentExecution.comparison_id == run.comparison_id, AgentExecution.id != run.id)
    session.execute(update(Job).where(Job.task_id.in_(others), Job.status == "READY").values(run_after=func.now()))


class RunStore:
    def __init__(self, engine: Engine, lease: Lease, execution_id: uuid.UUID):
        self._engine, self.lease, self.execution_id = engine, lease, execution_id
        self.stopping = threading.Event()

    def renew(self) -> None:
        with queue_session(self._engine) as session:
            kept = session.execute(
                update(Job).where(*self._mine()).values(lease_expires_at=datetime.now(UTC) + LEASE).returning(Job.id)
            ).first()
        if kept is None:
            self.stopping.set()

    def release(self) -> None:
        """Give the job back so another worker continues from the last saved step."""
        with queue_session(self._engine) as session:
            session.execute(update(Job).where(*self._mine()).values(status="READY", lease_owner=None))

    def _mine(self) -> tuple[Any, ...]:
        return Job.id == self.lease.job_id, Job.fence_token == self.lease.fence, Job.status == "LEASED"

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        with tenant_session(self._engine, self.lease.organisation_id) as session:
            held = session.scalars(select(Job.id).where(*self._mine()).with_for_update(read=True)).first()
            if held is None:
                self.stopping.set()
                raise LeaseLost
            yield session

    @contextmanager
    def reading(self) -> Iterator[Session]:
        with tenant_session(self._engine, self.lease.organisation_id) as session:
            yield session

    def check(self) -> None:
        if self.stopping.is_set():
            raise LeaseLost
        with self.reading() as session:
            if session.scalar(select(AgentExecution.cancel_requested_at).where(AgentExecution.id == self.execution_id)):
                raise RunCancelled

    # --- Steps -----------------------------------------------------------------------------------

    def begin(self, agent: str, branch: str, payload: dict[str, Any], deadline: datetime) -> AgentTask:
        """Start a step, or return it as it was if it already finished."""
        with self.transaction() as session:
            run = lock_run(session, self.execution_id)
            if run.cancel_requested_at is not None:
                raise RunCancelled
            task = session.scalars(
                select(AgentTask).where(
                    AgentTask.execution_id == self.execution_id,
                    AgentTask.agent_code == agent,
                    AgentTask.branch_key == branch,
                )
            ).first()
            if task is not None and task.status in ("COMPLETED", "PARTIAL", "FAILED", "BLOCKED"):
                return task
            if task is None:
                task = AgentTask(
                    organisation_id=self.lease.organisation_id,
                    execution_id=self.execution_id,
                    agent_code=agent,
                    branch_key=branch,
                    input=payload,
                )
                session.add(task)
            task.status, task.input, task.deadline_at = "RUNNING", payload, deadline
            task.attempt = (task.attempt or 0) + 1
            session.flush()
            add_event(session, run, "TASK_STARTED", "RUNNING", f"{agent} started", task)
            return task

    def finish(self, task: AgentTask, response: AgentResponse, save: Save | None) -> None:
        """Save the answer and everything that follows from it together, or not at all."""
        ok = response.output is not None
        with self.transaction() as session:
            run = lock_run(session, self.execution_id)
            row = session.get_one(AgentTask, task.id)
            row.status, row.output = response.status.value, response.output
            row.error = None if ok else {"errors": [e.model_dump() for e in response.errors]}
            row.checkpoint_version += 1
            if ok and response.output is not None and save is not None:
                save(session, response.output, row.id)
            message = f"{task.agent_code} finished" if ok else f"{task.agent_code} failed: {response.errors[0].message}"
            add_event(session, run, "TASK_COMPLETED" if ok else "TASK_FAILED", row.status, message, row)

    def retrying(self, task: AgentTask, reason: str) -> None:
        with self.transaction() as session:
            run = lock_run(session, self.execution_id)
            row = session.get_one(AgentTask, task.id)
            row.status = "RETRYING"
            add_event(session, run, "PROGRESS", "RETRYING", f"{task.agent_code} will try again: {reason}", row)


def lock_run(session: Session, execution_id: uuid.UUID) -> AgentExecution:
    return session.scalars(
        select(AgentExecution)
        .where(AgentExecution.id == execution_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


def add_event(
    session: Session,
    run: AgentExecution,
    kind: str,
    status: str,
    message: str,
    task: AgentTask | None = None,
    **extra: Any,
) -> None:
    """The caller holds the run's row lock, so numbers have no gaps and no repeats."""
    last = session.scalar(select(func.max(ExecutionEvent.seq)).where(ExecutionEvent.execution_id == run.id)) or 0
    total, done = session.execute(
        select(
            func.count(), func.count().filter(AgentTask.status.in_(("COMPLETED", "PARTIAL", "FAILED", "BLOCKED")))
        ).where(AgentTask.execution_id == run.id)
    ).one()
    session.add(
        ExecutionEvent(
            organisation_id=run.organisation_id,
            execution_id=run.id,
            seq=last + 1,
            event_type=kind,
            payload={
                "executionId": str(run.id),
                "taskId": str(task.id) if task else None,
                "agentId": task.agent_code if task else None,
                "status": status,
                "completed": done,
                "total": total,
                "timestamp": datetime.now(UTC).isoformat(),
                "message": message,
                **extra,
            },
        )
    )
    session.flush()
