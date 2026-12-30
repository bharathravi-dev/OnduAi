"""Runs with one agent that are not campaigns: drafts, advice and watching a company.

Each kind says what the agent is asked, which answers are refused and what is saved. Everything it saves is a
draft or advice; people approve it elsewhere.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import policy
from app.agents.runtime import Check
from app.models import tables as t
from app.orchestration.run import AgentRun, as_ids, event_key, signal_claim_id
from app.orchestration.store import Save
from app.services import drafts, watching
from app.services.assist import AGENTS
from app.services.locks import lock
from app.services.notices import watch_events

MIN_FEEDBACK = 20


@dataclass(frozen=True)
class Work:
    check: Check
    save: Save | None = None
    records: dict[str, Any] = field(default_factory=dict)


class AssistRun(AgentRun):
    _nothing = "The agent could not finish this. Nothing was saved."

    def _read(self, run: t.AgentExecution) -> None:
        self._data = run.snapshot
        campaign_id = run.snapshot["input"].get("campaignId")
        self._campaign_id = uuid.UUID(campaign_id) if campaign_id else None
        self._as_of = datetime.fromisoformat(run.snapshot["asOf"])

    def _run(self) -> tuple[int, int]:
        kind, request = self._data["kind"], dict(self._data["input"])
        if kind == "WATCH":
            return self._watch(request)
        prepare: dict[str, Callable[[dict[str, Any]], Work]] = {
            "DRAFT_SERVICES": self._services,
            "DRAFT_PROFILE": self._profile,
            "DRAFT_OUTREACH": self._outreach,
            "LEARN": self._learn,
            "REVIEW_DRAFT": self._review,
        }
        work = prepare[kind](request)
        out = self._step(AGENTS[kind], "", request, records=work.records, check=work.check, save=work.save)
        return int(out is None), 1

    # --- Services from documents (AG-002) ---------------------------------------------------------

    def _services(self, request: dict[str, Any]) -> Work:
        def check(out: dict[str, Any]) -> list[str]:
            problems, names = [], set()
            for i, service in enumerate(out["capabilities"]):
                name = service["serviceName"].strip().lower()
                if name in names:
                    problems.append(f"capabilities[{i}] repeats a service")
                names.add(name)
                if service["serviceId"] is not None:
                    problems.append(f"capabilities[{i}].serviceId must be null, because this is a new draft")
                if not service["evidenceIds"]:
                    problems.append(f"capabilities[{i}] needs evidence, or must be left out")
                if service["caseStudyReferences"]:
                    problems.append(f"capabilities[{i}].caseStudyReferences must be empty; none is on record")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            if not out["capabilities"]:
                return
            lock(session, self._organisation_id, "capability-version")
            last = session.scalar(select(func.max(t.CapabilityVersion.version_no))) or 0
            version = t.CapabilityVersion(
                id=uuid.uuid5(task_id, "services"), organisation_id=self._organisation_id, version_no=last + 1
            )
            session.add(version)
            session.flush()
            # The same service keeps its key, so later lists do not make its opportunities look new.
            keys: dict[str, str] = {
                name.lower(): key
                for name, key in session.execute(
                    select(t.Capability.name, t.Capability.service_key).order_by(t.Capability.created_at)
                )
            }
            for service in out["capabilities"]:
                name = service["serviceName"].strip()
                slug = "-".join(re.findall(r"[a-z0-9]+", name.lower()))[:80] or uuid.uuid4().hex
                row = t.Capability(
                    organisation_id=self._organisation_id,
                    capability_version_id=version.id,
                    service_key=keys.get(name.lower(), slug),
                    name=name,
                    description=service["description"],
                    industries=service["targetIndustries"],
                    technologies=service["technologies"],
                    problems=service["businessProblemsSolved"],
                )
                session.add(row)
                session.flush()
                for evidence_id in dict.fromkeys(as_ids(service["evidenceIds"])):
                    session.add(
                        t.CapabilityEvidence(
                            organisation_id=self._organisation_id, capability_id=row.id, evidence_id=evidence_id
                        )
                    )

        return Work(check, save)

    # --- Customer profile (AG-003) ----------------------------------------------------------------

    def _profile(self, request: dict[str, Any]) -> Work:
        def check(out: dict[str, Any]) -> list[str]:
            profile = out["profile"]
            low, high = profile["minEmployees"], profile["maxEmployees"]
            problems = [] if None in (low, high) or low <= high else ["minEmployees is above maxEmployees"]
            if not (profile["industries"] or profile["businessChallenges"]):
                problems.append("the profile needs an industry or a business challenge to search for")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            name = self._data["name"]
            lock(session, self._organisation_id, "customer-profile")
            last = session.scalar(select(func.max(t.CustomerProfile.version_no)).where(t.CustomerProfile.name == name))
            session.add(
                t.CustomerProfile(
                    id=uuid.uuid5(task_id, "profile"),
                    organisation_id=self._organisation_id,
                    name=name,
                    version_no=(last or 0) + 1,
                    profile=out["profile"],
                )
            )

        return Work(check, save)

    # --- Outreach draft (AG-012) and its review (AG-015) --------------------------------------------

    def _outreach(self, request: dict[str, Any]) -> Work:
        def check(out: dict[str, Any]) -> list[str]:
            problems = []
            if not out["evidenceIds"]:
                problems.append("evidenceIds must name the sources of the facts in the draft")
            if out["caseStudyReferences"]:
                problems.append("caseStudyReferences must be empty; none is on record")
            if policy.private_text(out["subject"], out["body"], out["nextAction"]):
                problems.append("the draft may not hold an e-mail address or phone number")
            if found := policy.PROMISE.search(out["body"]):
                problems.append(f"the draft may not say “{found[0]}”")
            if (out["subject"] is None) == (request["channel"] == "EMAIL_DRAFT"):
                problems.append("an e-mail draft needs a subject, and a message must not have one")
            if len(out["body"]) > drafts.MAX_BODY:
                problems.append(f"the body may have at most {drafts.MAX_BODY} characters")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            drafts.add_revision(
                session,
                self._organisation_id,
                draft_id=uuid.uuid5(task_id, "draft"),
                opportunity_id=uuid.UUID(request["opportunityId"]),
                channel=request["channel"],
                subject=out["subject"],
                body=out["body"],
                evidence_ids=as_ids(out["evidenceIds"]),
                purpose=self._data.get("purpose", "FIRST_MESSAGE"),
            )

        # The agent's fixed input has no field for this, so it is told through the stored records.
        return Work(check, save, {k: self._data[k] for k in ("purpose", "conversation") if k in self._data})

    def _review(self, request: dict[str, Any]) -> Work:
        findings = self._data["findings"]
        failed = [f["rule"] for f in findings if not f["passed"]]
        rules = {r["id"] for r in policy.RULES}

        def check(out: dict[str, Any]) -> list[str]:
            problems = []
            if failed and out["recommendation"] == "ALLOW":
                problems.append(f"the server's check of {', '.join(failed)} failed, so ALLOW is not possible")
            if unknown := sorted(set(out["policyReferences"]) - rules):
                problems.append(f"policyReferences has unknown rules: {', '.join(unknown)}")
            if not out["reasons"]:
                problems.append("reasons may not be empty")
            return problems

        return Work(check, records={"serverChecks": findings, "draft": self._data["draft"]})

    # --- Feedback (AG-014) ------------------------------------------------------------------------

    def _learn(self, request: dict[str, Any]) -> Work:
        given = set(request["feedbackIds"])

        def check(out: dict[str, Any]) -> list[str]:
            problems = []
            if out["sampleSize"] != len(given):
                problems.append(f"sampleSize must be {len(given)}")
            enough = len(given) >= request["minSampleSize"]
            if out["insufficientData"] == enough:
                problems.append(f"insufficientData must be {str(not enough).lower()}")
            if not enough and out["proposals"]:
                problems.append("there may be no proposal while there is too little feedback")
            for i, proposal in enumerate(out["proposals"]):
                if not proposal["feedbackIds"] or not set(proposal["feedbackIds"]) <= given:
                    problems.append(f"proposals[{i}] must name feedback from the request")
            return problems

        return Work(check)

    # --- Watching a company (AG-013, then AG-011) -----------------------------------------------------

    def _watch(self, request: dict[str, Any]) -> tuple[int, int]:
        company_id = uuid.UUID(request["companyIds"][0])
        since, until = request["since"][:10], request["until"][:10]

        def check(out: dict[str, Any]) -> list[str]:
            problems = []
            if out["checkedCompanyIds"] != request["companyIds"]:
                problems.append("checkedCompanyIds must be the companies in the request")
            for i, change in enumerate(out["changes"]):
                if change["companyId"] != str(company_id):
                    problems.append(f"changes[{i}].companyId is not on the watch list")
                if not change["evidenceIds"]:
                    problems.append(f"changes[{i}] needs evidence")
                if change["eventDate"] and not since <= change["eventDate"] <= until:
                    problems.append(f"changes[{i}].eventDate is outside the period")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            known = watching.known_sources(session, company_id)
            for change in out["changes"]:
                sources = session.scalars(
                    select(t.Evidence).where(t.Evidence.id.in_(as_ids(change["evidenceIds"]))).order_by(t.Evidence.id)
                ).all()
                # The same page or the same text again is the same event, whatever the agent calls it.
                if any(e.content_hash in known for e in sources):
                    continue
                known.update(e.content_hash for e in sources)
                signal = watching.as_signal(change, sources[0])
                claim_id = signal_claim_id(task_id, signal)
                self._save_claim(
                    session,
                    company_id,
                    claim_id,
                    {
                        "text": f"{signal['title']}: {signal['description']}",
                        "kind": "FACT",
                        "evidenceIds": change["evidenceIds"],
                        "confidence": None,
                    },
                )
                session.execute(
                    insert(t.BuyingSignal)
                    .values(
                        organisation_id=self._organisation_id,
                        company_id=company_id,
                        event_key=event_key(signal),
                        type=signal["signalType"],
                        title=signal["title"],
                        description=signal["description"],
                        event_date=signal["day"],
                        strength=change["materiality"],
                        claim_id=claim_id,
                    )
                    .on_conflict_do_nothing()
                )

        out = self._step("AG-013", str(company_id), request, check=check, save=save)
        if out is None:
            return 1, 1
        with self._store.reading() as session:
            events = watching.saved_signals(session, self._store.execution_id, company_id)
        checked = self._verify_events(company_id, events)
        if checked:
            with self._store.transaction() as session:
                run = session.get_one(t.AgentExecution, self._store.execution_id)
                watch_events(session, run, company_id, checked)
        return int(checked is None), 1

    def _verify_events(self, company_id: uuid.UUID, events: list[dict[str, Any]]) -> list[uuid.UUID] | None:
        return self._verify(company_id, {"signals": events}, "AG-013") if events else []

    def _ended(self, session: Session, run: t.AgentExecution) -> None:
        if self._data["kind"] == "WATCH":
            watching.after_check(session, self._settings, run, self._as_of)
