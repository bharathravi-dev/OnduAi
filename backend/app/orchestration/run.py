"""What every kind of run shares: leases, limits, saved steps, retries and checking claims against their sources."""

import hashlib
import logging
import random
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from app.agents.registry import get_agent
from app.agents.runtime import AgentRuntime, Check
from app.config import Settings
from app.models import tables as t
from app.orchestration.store import LeaseLost, RunCancelled, RunStore, Save, add_event, lock_run, release_next
from app.plugins.manifest import find
from app.plugins.packs import PackError, Skill, load_pack
from app.schemas.contracts import AgentMode, AgentRequest, AgentResponse, Constraints, RequestMetadata, RunMode
from app.services.notices import run_ended
from app.services.opportunity import recency

log = logging.getLogger("onduai.run")
RETRY_DELAYS = (1.0, 2.0, 4.0)
MAX_CLAIMS = 14  # one tool call each, within the limit of 15 per task


class RunFailed(Exception):
    """The run cannot continue. The message is shown to the user."""


class OutOfTime(Exception):
    pass


class AgentRun:
    _nothing = "No company could be completed."
    _campaign_id: uuid.UUID | None = None
    _max_results: int = 1
    _as_of: datetime
    _max_signal_days: int = 90

    def __init__(
        self, engine: Engine, settings: Settings, runtime: AgentRuntime, tools: frozenset[str], store: RunStore
    ):
        self._engine, self._settings, self._runtime, self._tools, self._store = engine, settings, runtime, tools, store
        self._delays = RETRY_DELAYS

    def execute(self) -> None:
        if not self._start():
            return
        try:
            self._skills = self._load_skills()
            failed, total = self._run()
        except LeaseLost:
            raise
        except RunCancelled:
            self._finish("CANCELLED", "The run was cancelled. Finished work is kept.")
        except RunFailed as exc:
            self._finish("FAILED", str(exc))
        except OutOfTime:
            self._finish("PARTIAL", "The run reached its time limit. Finished work is kept.")
        except Exception:
            log.exception("run failed", extra={"execution_id": str(self._store.execution_id)})
            self._finish("FAILED", "The run stopped because of an internal error.")
        else:
            if total and failed == total:
                self._finish("FAILED", self._nothing)
            elif self._has_failed_steps():
                self._finish("PARTIAL", "Some steps failed. Finished work is kept.")
            else:
                self._finish("COMPLETED", "The run finished.")

    def _start(self) -> bool:
        with self._store.transaction() as session:
            run = lock_run(session, self._store.execution_id)
            if run.finished_at is not None:
                self._close_job(session, "DONE")
                return False
            if run.status == "QUEUED":
                run.status, run.started_at = "RUNNING", datetime.now(UTC)
                add_event(session, run, "RUN_STARTED", "RUNNING", "The run started")
            started = run.started_at or datetime.now(UTC)
            self._deadline = started + timedelta(seconds=self._settings.run_seconds)
            self._model_id, self._pack = run.snapshot["modelId"], run.snapshot.get("agentPack")
            self._read(run)
            self._requested_by, self._organisation_id = run.requested_by, run.organisation_id
            self._mode, self._agent_mode = RunMode(run.mode), AgentMode(run.agent_mode)
            self._budget = run.budget
            self._calls_used = run.tool_calls_used
        return True

    def _read(self, run: t.AgentExecution) -> None:
        """Read what the user approved from the run's snapshot. Sets the campaign, the limits and the date."""
        raise NotImplementedError

    def _run(self) -> tuple[int, int]:
        """Do the work. Returns how many parts failed and how many there were."""
        raise NotImplementedError

    def _ended(self, session: Session, run: t.AgentExecution) -> None:
        """Called in the transaction that ends the run."""

    def _load_skills(self) -> dict[str, Skill]:
        """BMAD mode: the agents' skills, only if the files are the ones that were approved."""
        if self._agent_mode is AgentMode.NATIVE:
            return {}
        pack = self._pack or {}
        installed = find(self._settings.plugin_dir, pack.get("name", ""))
        if installed is None or not installed.digest or installed.digest != pack.get("digest"):
            raise RunFailed("The agent pack was changed or removed after this run was requested.")
        try:
            return load_pack(installed)
        except (PackError, OSError, UnicodeDecodeError):
            raise RunFailed("The agent pack could not be read.") from None

    def _prompt_version(self, agent: str) -> str:
        pack = self._pack
        return f"{pack['name']}@{pack['version']}" if pack else get_agent(agent).prompt_version

    # --- Claims ---

    def _save_claim(self, session: Session, company_id: uuid.UUID, claim_id: uuid.UUID, item: dict[str, Any]) -> None:
        if session.get(t.Claim, claim_id) is not None:  # the same event listed twice
            return
        session.add(
            t.Claim(
                id=claim_id,
                organisation_id=self._organisation_id,
                company_id=company_id,
                execution_id=self._store.execution_id,
                text=item["text"],
                claim_kind=item["kind"],
                confidence=item["confidence"],
            )
        )
        session.flush()
        for evidence_id in dict.fromkeys(as_ids(item["evidenceIds"])):
            session.add(
                t.ClaimEvidence(
                    organisation_id=self._organisation_id,
                    claim_id=claim_id,
                    evidence_id=evidence_id,
                    relation="SUPPORTS",
                )
            )

    def _verify(
        self, company_id: uuid.UUID, events: dict[str, Any] | None, found_by: str = "AG-006"
    ) -> list[uuid.UUID] | None:
        """Check the claims and return the IDs of signals that may be used. None means that checking failed."""
        with self._store.reading() as session:
            signal_task = session.scalars(
                select(t.AgentTask.id).where(
                    t.AgentTask.execution_id == self._store.execution_id,
                    t.AgentTask.agent_code == found_by,
                    t.AgentTask.branch_key == str(company_id),
                )
            ).one()
            by_claim = {signal_claim_id(signal_task, s): s for s in (events or {"signals": []})["signals"]}
            rows = session.execute(
                select(t.Claim.id, t.Claim.text, func.array_agg(t.ClaimEvidence.evidence_id))
                .join(t.ClaimEvidence, t.ClaimEvidence.claim_id == t.Claim.id)
                .where(
                    t.Claim.execution_id == self._store.execution_id,
                    t.Claim.company_id == company_id,
                    t.Claim.claim_kind == "FACT",
                    t.ClaimEvidence.relation == "SUPPORTS",
                )
                .group_by(t.Claim.id)
                .order_by(t.Claim.id)
            ).all()
        ordered = sorted(rows, key=lambda r: r[0] not in by_claim)[:MAX_CLAIMS]  # signals first
        if not ordered:
            return []
        evidence = {str(claim_id): {str(i) for i in ids} for claim_id, _text, ids in ordered}

        def check(out: dict[str, Any]) -> list[str]:
            problems = []
            if sorted(r["claimId"] for r in out["results"]) != sorted(evidence):
                problems.append("results must contain each claim in the request exactly once")
            for r in out["results"]:
                if not set(r["supportingEvidenceIds"]) <= evidence.get(r["claimId"], set()):
                    problems.append(f"claim {r['claimId']} may be supported only by its own evidence")
                if r["status"] == "VERIFIED" and not r["supportingEvidenceIds"]:
                    problems.append(f"claim {r['claimId']} cannot be VERIFIED without supporting evidence")
                if r["status"] == "CONTRADICTED" and not r["contradictingEvidenceIds"]:
                    problems.append(f"claim {r['claimId']} needs the evidence that contradicts it")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            for r in sorted(out["results"], key=lambda r: r["claimId"]):
                claim = session.get_one(t.Claim, uuid.UUID(r["claimId"]))
                against = as_ids(r["contradictingEvidenceIds"])
                claim.verification_status = "CONTRADICTED" if against else r["status"]
                claim.confidence, claim.verified_at = r["confidence"], datetime.now(UTC)
                claim.verifier_version = f"AG-011:{self._prompt_version('AG-011')}:{self._model_id}"
                for evidence_id in dict.fromkeys(against):
                    session.add(
                        t.ClaimEvidence(
                            organisation_id=self._organisation_id,
                            claim_id=claim.id,
                            evidence_id=evidence_id,
                            relation="CONTRADICTS",
                        )
                    )
                if claim.id in by_claim:
                    self._save_signal_status(session, company_id, claim, by_claim[claim.id], r["recency"])

        out = self._step(
            "AG-011",
            str(company_id),
            {
                "claims": [
                    {"claimId": str(claim_id), "text": text, "evidenceIds": [str(i) for i in ids]}
                    for claim_id, text, ids in ordered
                ],
                "asOf": self._as_of.isoformat(),
            },
            check=check,
            save=save,
        )
        if out is None:
            return None
        keys = [event_key(s) for s in by_claim.values()]
        with self._store.reading() as session:
            return list(
                session.scalars(
                    select(t.BuyingSignal.id)
                    .where(
                        t.BuyingSignal.company_id == company_id,
                        t.BuyingSignal.event_key.in_(keys),
                        t.BuyingSignal.claim_id.in_(list(by_claim)),
                        t.BuyingSignal.status == "VERIFIED",
                    )
                    .order_by(t.BuyingSignal.id)
                )
            )

    def _save_signal_status(
        self, session: Session, company_id: uuid.UUID, claim: t.Claim, signal: dict[str, Any], model_recency: str
    ) -> None:
        row = session.scalars(
            select(t.BuyingSignal).where(
                t.BuyingSignal.company_id == company_id, t.BuyingSignal.event_key == event_key(signal)
            )
        ).one()
        fresh = recency(row.event_date, self._as_of.date(), self._max_signal_days)
        status = claim.verification_status
        if status == "VERIFIED":
            if "STALE" in (fresh, model_recency):
                status = "STALE"
            elif fresh == "UNKNOWN":
                status = "PARTIALLY_VERIFIED"
        row.status, row.claim_id, row.strength = status, claim.id, signal["strength"]

    # --- Steps ---------------------------------------------------------------------------------

    def _step(
        self,
        agent: str,
        branch: str,
        payload: dict[str, Any],
        *,
        records: dict[str, Any] | None = None,
        check: Check | None = None,
        save: Save | None = None,
    ) -> dict[str, Any] | None:
        """Run one agent and save its answer. A step that finished before a restart is not run again."""
        for attempt in range(len(self._delays) + 1):
            now = datetime.now(UTC)
            if now >= self._deadline:
                raise OutOfTime
            limit = min(self._deadline, now + timedelta(seconds=self._settings.agent_seconds))
            task = self._store.begin(agent, branch, payload, limit)
            if task.status != "RUNNING":
                return task.output
            response = self._runtime.invoke(
                self._request(task, payload, limit),
                records=records,
                check=check,
                stop=self._store.check,
                skill=self._skills.get(agent),
            )
            if self._can_retry(response, attempt):
                self._store.retrying(task, response.errors[0].message)
                delay = self._delays[attempt]
                self._store.stopping.wait(delay + random.uniform(0, delay / 4))  # noqa: S311
                self._store.check()
                continue
            self._store.finish(task, response, save)
            return response.output
        raise AssertionError("the last attempt always returns")

    def _can_retry(self, response: AgentResponse, attempt: int) -> bool:
        return bool(response.errors) and response.errors[0].retryable and attempt < len(self._delays)

    def _request(self, task: t.AgentTask, payload: dict[str, Any], deadline: datetime) -> AgentRequest:
        definition = get_agent(task.agent_code)
        return AgentRequest(
            request_id=uuid.uuid4(),
            execution_id=self._store.execution_id,
            task_id=task.id,
            organisation_id=self._organisation_id,
            campaign_id=self._campaign_id,
            agent_id=task.agent_code,
            input=payload,
            constraints=Constraints(
                deadline_at=deadline,
                max_results=self._max_results,
                max_tool_calls=self._settings.max_task_tool_calls,
                max_tokens=self._budget["maxTokens"],
                max_cost_usd=self._budget["maxCostUsd"],
                allowed_tools=sorted(definition.max_tools & self._tools),
            ),
            metadata=RequestMetadata(
                requested_by=self._requested_by,
                timestamp=datetime.now(UTC),
                schema_version=definition.schema_version,
                prompt_version=self._prompt_version(task.agent_code),
                model_id=self._model_id,
                mode=self._mode,
                agent_mode=self._agent_mode,
            ),
        )

    def _note(self, message: str) -> None:
        with self._store.transaction() as session:
            add_event(session, lock_run(session, self._store.execution_id), "PROGRESS", "RUNNING", message)

    def _has_failed_steps(self) -> bool:
        with self._store.reading() as session:
            return (
                session.scalars(
                    select(t.AgentTask.id).where(
                        t.AgentTask.execution_id == self._store.execution_id,
                        t.AgentTask.agent_code != "AG-001",  # its fallback is the fixed order
                        t.AgentTask.status.in_(("FAILED", "BLOCKED")),
                    )
                ).first()
                is not None
            )

    def _finish(self, status: str, message: str) -> None:
        with self._store.transaction() as session:
            run = lock_run(session, self._store.execution_id)
            run.status, run.finished_at = status, datetime.now(UTC)
            session.execute(
                update(t.AgentTask)
                .where(t.AgentTask.execution_id == run.id, t.AgentTask.status.in_(("PENDING", "RUNNING", "RETRYING")))
                .values(status="CANCELLED")
            )
            add_event(session, run, "RUN_FINISHED", status, message)
            release_next(session, run)
            run_ended(session, run)
            self._ended(session, run)
            self._close_job(session, "CANCELLED" if status == "CANCELLED" else "DONE")

    def _close_job(self, session: Session, status: str) -> None:
        session.execute(update(t.Job).where(t.Job.id == self._store.lease.job_id).values(status=status))


def event_key(signal: dict[str, Any]) -> str:
    """The same event found again gets the same key, whatever the case or punctuation of its title."""
    words = " ".join(re.findall(r"[a-z0-9]+", signal["title"].lower()))
    return hashlib.sha256(f"{signal['signalType']}|{signal['eventDate']}|{words}".encode()).hexdigest()


def signal_claim_id(task_id: uuid.UUID, signal: dict[str, Any]) -> uuid.UUID:
    return uuid.uuid5(task_id, f"signal:{event_key(signal)}")


def as_ids(values: list[Any]) -> list[uuid.UUID]:
    return [uuid.UUID(str(v)) for v in values]
