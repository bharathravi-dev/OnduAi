"""One campaign run (specification section 6.1). Python decides the order, the limits and what is saved."""

import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.agents.about import ABOUT
from app.models import tables as t
from app.orchestration.plan import check_plan, plan_from, stages
from app.orchestration.run import (
    AgentRun,
    LeaseLost,
    OutOfTime,
    RunCancelled,
    RunFailed,
    as_ids,
    event_key,
    signal_claim_id,
)
from app.orchestration.store import add_event
from app.policy import private_text
from app.services.locks import lock
from app.services.opportunity import evidence_gate, excluded_by_profile, prepare_factors
from app.services.scoring import Factor, Tier, calculate
from app.tools.internal import capability_records

log = logging.getLogger("onduai.run")
RETRY_DELAYS = (1.0, 2.0, 4.0)
MAX_CLAIMS = 14  # one tool call each, within the limit of 15 per task
CONTACT_DAYS = 365  # an older page does not prove that someone still has the job
RESEARCH_SECTIONS = (
    "overview",
    "products",
    "technologies",
    "recentDevelopments",
    "businessChallenges",
    "growthInitiatives",
)


@dataclass(frozen=True)
class Snapshot:
    """What the user approved, frozen when the run was requested."""

    campaign_id: uuid.UUID
    objective: str
    icp_id: uuid.UUID
    profile: dict[str, Any]
    capability_version_id: uuid.UUID
    scoring_config_id: uuid.UUID
    max_companies: int
    as_of: datetime
    max_signal_days: int
    optional_agents: list[str]
    picked: list[dict[str, Any]]


@dataclass(frozen=True)
class Lead:
    company_id: uuid.UUID
    domain: str
    employees: int | None
    evidence_ids: list[uuid.UUID]


def published_days(session: Session, evidence: list[str]) -> set[str]:
    dates = session.scalars(select(t.Evidence.published_at).where(t.Evidence.id.in_(as_ids(evidence))))
    return {d.astimezone(UTC).date().isoformat() for d in dates if d}


def check_services(out: dict[str, Any], approved: set[str]) -> list[str]:
    problems = [
        f"Service {c['serviceId']} is not approved" for c in out["capabilities"] if c["serviceId"] not in approved
    ]
    if approved and not out["capabilities"]:
        problems.append(f"There are {len(approved)} approved services. get_capability_profile returns them")
    return problems


class CampaignRun(AgentRun):
    _snapshot: Snapshot

    def _read(self, run: t.AgentExecution) -> None:
        self._snapshot = snap = _read_snapshot(run.snapshot)
        self._campaign_id, self._max_results = snap.campaign_id, snap.max_companies
        self._as_of, self._max_signal_days = snap.as_of, snap.max_signal_days

    def _run(self) -> tuple[int, int]:
        snap = self._snapshot
        left = max(int((self._deadline - datetime.now(UTC)).total_seconds()), 0)
        proposed = self._step(
            "AG-001",
            "",
            {
                "objective": snap.objective,
                "approvedIcpId": str(snap.icp_id),
                "capabilityVersionId": str(snap.capability_version_id),
                "maxCompanies": snap.max_companies,
                "enabledOptionalAgents": snap.optional_agents,
                "remainingToolCalls": max(self._budget["maxToolCalls"] - self._calls_used, 0),
                "remainingSeconds": left,
            },
            records={
                "permittedStages": [
                    {"agentId": code, "dependsOn": sorted(needed), "does": ABOUT[code].does}
                    for code, needed in stages(snap.optional_agents).items()
                ]
            },
            check=lambda out: check_plan(out, snap.max_companies, snap.optional_agents),
        )
        plan = plan_from(proposed, snap.max_companies, snap.optional_agents)
        if plan.warning:
            self._note(plan.warning)

        with self._store.reading() as session:
            services = capability_records(session, snap.capability_version_id)
        approved = {s["serviceId"] for s in services if s["evidenceIds"]}
        knowledge = self._step(
            "AG-002",
            "",
            {
                "organisationId": str(self._organisation_id),
                "mode": "RETRIEVE",
                "documentIds": [],
                "query": snap.objective,
                "capabilityVersionId": str(snap.capability_version_id),
            },
            check=lambda out: check_services(out, approved),
        )
        if not knowledge or not knowledge["capabilities"]:
            raise RunFailed("No approved Tarento service was found, so no company can be matched.")

        leads = self._discover(len(snap.picked) or plan.max_companies)
        if not leads:
            return 0, 0
        workers = min(self._settings.parallel_companies, len(leads))
        with ThreadPoolExecutor(workers, thread_name_prefix="company") as pool:
            results = [pool.submit(self._company, lead, approved) for lead in leads]
        # Every branch has ended here. A stop applies to the run, so it is raised before other errors are judged.
        errors = [e for e in (r.exception() for r in results) if e is not None]
        for kind in (LeaseLost, RunCancelled, OutOfTime):
            for error in errors:
                if isinstance(error, kind):
                    raise error
        for error in errors:
            log.error("company branch failed", exc_info=error)
        failed = len(errors) + sum(1 for r in results if r.exception() is None and not r.result())
        return failed, len(leads)

    # --- Discovery -----------------------------------------------------------------------------

    def _discover(self, limit: int) -> list[Lead]:
        snap = self._snapshot
        with self._store.reading() as session:
            suppressed = session.scalars(
                select(t.Company.canonical_domain)
                .join(t.SuppressionEntry, t.SuppressionEntry.company_id == t.Company.id)
                .where(t.SuppressionEntry.active)
                .order_by(t.Company.canonical_domain)
            ).all()

        def check(out: dict[str, Any]) -> list[str]:
            problems = [f"{c['name']} needs evidence" for c in out["candidates"] if not c["evidenceIds"]]
            if len(out["candidates"]) > limit:
                problems.append(f"at most {limit} candidates are allowed")
            if snap.picked:
                chosen = {p["domain"] for p in snap.picked}
                others = [c["domain"] for c in out["candidates"] if normal_domain(c["domain"]) not in chosen]
                problems += [f"{d} is not one of the companies in records.picked" for d in others]
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            seen: set[str] = set()
            for candidate in sorted(out["candidates"], key=lambda c: normal_domain(c["domain"]) or ""):
                domain = normal_domain(candidate["domain"])
                if domain is None or domain in seen or domain in suppressed:
                    continue
                seen.add(domain)
                # Identity is proven by a page on the company's own site, not by the model's word.
                own_page = session.scalars(
                    select(t.Evidence.id).where(
                        t.Evidence.id.in_(as_ids(candidate["evidenceIds"])),
                        t.Evidence.publisher == domain,
                        t.Evidence.source_type == "COMPANY_SITE",
                    )
                ).first()
                if own_page is None:
                    continue
                self._save_lead(session, domain, candidate)

        objective = snap.objective
        if snap.picked:
            objective += ". A person chose the companies in records.picked. Check only those and add no other"
        out = self._step(
            "AG-004",
            "",
            {
                "icpId": str(snap.icp_id),
                "profile": snap.profile,
                "objective": objective,
                "limit": limit,
                "excludedDomains": list(suppressed),
            },
            records={"picked": snap.picked} if snap.picked else None,
            check=check,
            save=save,
        )
        if out is None:
            raise RunFailed("Company discovery failed, so there is nothing to research.")
        found = {normal_domain(c["domain"]): c for c in reversed(out["candidates"])}
        with self._store.reading() as session:
            rows = session.execute(
                select(t.Company.id, t.Company.canonical_domain)
                .join(t.Lead, t.Lead.company_id == t.Company.id)
                .where(
                    t.Lead.campaign_id == snap.campaign_id,
                    t.Lead.status != "DISQUALIFIED",
                    t.Company.canonical_domain.in_([d for d in found if d]),
                )
                .order_by(t.Company.canonical_domain)
            ).all()
        return [
            Lead(company_id, domain, found[domain]["employeeCount"], as_ids(found[domain]["evidenceIds"]))
            for company_id, domain in rows
        ]

    def _save_lead(self, session: Session, domain: str, candidate: dict[str, Any]) -> None:
        session.execute(
            insert(t.Company)
            .values(
                organisation_id=self._organisation_id,
                canonical_domain=domain,
                legal_name=candidate["name"],
                industry=candidate["industry"],
                geography=candidate["geography"],
                identity_status="VERIFIED",
            )
            .on_conflict_do_update(
                index_elements=["organisation_id", "canonical_domain"], set_={"identity_status": "VERIFIED"}
            )
        )
        company_id = session.scalars(select(t.Company.id).where(t.Company.canonical_domain == domain)).one()
        excluded = excluded_by_profile(self._snapshot.profile, candidate["industry"])
        session.execute(
            insert(t.Lead)
            .values(
                organisation_id=self._organisation_id,
                campaign_id=self._snapshot.campaign_id,
                company_id=company_id,
                discovery_reason=candidate["discoveryReason"],
                status="DISQUALIFIED" if excluded else "NEW",
            )
            .on_conflict_do_nothing()
        )

    # --- One company ---------------------------------------------------------------------------

    def _company(self, lead: Lead, approved: set[str]) -> bool:
        """Research, verify, match and score one company. False means that it could not be completed."""
        with ThreadPoolExecutor(2, thread_name_prefix="research") as pool:
            research, signals = pool.submit(self._research, lead), pool.submit(self._signals, lead)
        found, events = research.result(), signals.result()
        if found is None and events is None:
            return False
        verified = self._verify(lead.company_id, events)
        if verified is None:
            return False
        done = True
        if verified:
            matches = self._match(lead, verified, approved)
            done = matches is not None
            contact = self._enrich(lead, matches or [])
            for match in matches or []:
                done = self._score(lead, match, contact) and done
        self._set_lead_status(lead)
        return done

    def _research(self, lead: Lead) -> dict[str, Any] | None:
        def check(out: dict[str, Any]) -> list[str]:
            problems = [] if out["companyId"] == str(lead.company_id) else ["companyId must be the one in the request"]
            for section in RESEARCH_SECTIONS:
                for i, item in enumerate(out[section]):
                    if item["kind"] == "FACT" and not item["evidenceIds"]:
                        problems.append(f"{section}[{i}] is a FACT and needs evidence")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            for section in RESEARCH_SECTIONS:
                for i, item in enumerate(out[section]):
                    self._save_claim(session, lead.company_id, uuid.uuid5(task_id, f"{section}:{i}"), item)

        return self._step(
            "AG-005",
            str(lead.company_id),
            {
                "companyId": str(lead.company_id),
                "domain": lead.domain,
                "objective": self._snapshot.objective,
                "asOf": self._snapshot.as_of.isoformat(),
            },
            check=check,
            save=save,
        )

    def _signals(self, lead: Lead) -> dict[str, Any] | None:
        types = self._snapshot.profile["buyingSignalTypes"]
        limit = 10

        def check(out: dict[str, Any]) -> list[str]:
            problems = [] if len(out["signals"]) <= limit else [f"at most {limit} signals are allowed"]
            for i, s in enumerate(out["signals"]):
                if s["companyId"] != str(lead.company_id):
                    problems.append(f"signals[{i}].companyId must be the one in the request")
                if not s["evidenceIds"]:
                    problems.append(f"signals[{i}] needs evidence")
                if types and s["signalType"] not in types:
                    problems.append(
                        f"signals[{i}].signalType was not asked for. Leave it out, or use {', '.join(types)}"
                    )
            with self._store.reading() as session:
                for i, s in enumerate(out["signals"]):
                    days = published_days(session, s["evidenceIds"])
                    if s["publishedAt"] and s["publishedAt"][:10] not in days:
                        right = " or ".join(f"{d}T00:00:00Z" for d in sorted(days)) or "null"
                        problems.append(f"signals[{i}].publishedAt is not the date of its source. Write {right}")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            known = aliased(t.BuyingSignal)
            for signal in sorted(out["signals"], key=event_key):
                claim_id = signal_claim_id(task_id, signal)
                claim = {
                    "text": f"{signal['title']}: {signal['description']}",
                    "kind": "FACT",
                    "evidenceIds": signal["evidenceIds"],
                    "confidence": signal["confidence"],
                }
                self._save_claim(session, lead.company_id, claim_id, claim)
                # A watch may have saved this event before without knowing its type.
                session.execute(
                    update(t.BuyingSignal)
                    .where(
                        t.BuyingSignal.company_id == lead.company_id,
                        t.BuyingSignal.event_key == event_key(signal | {"signalType": "OTHER"}),
                        ~exists().where(known.company_id == lead.company_id, known.event_key == event_key(signal)),
                    )
                    .values(event_key=event_key(signal), type=signal["signalType"])
                )
                session.execute(
                    insert(t.BuyingSignal)
                    .values(
                        organisation_id=self._organisation_id,
                        company_id=lead.company_id,
                        event_key=event_key(signal),
                        type=signal["signalType"],
                        title=signal["title"],
                        description=signal["description"],
                        event_date=date.fromisoformat(signal["eventDate"]) if signal["eventDate"] else None,
                        strength=signal["strength"],
                        claim_id=claim_id,
                        status="PENDING",
                    )
                    # A known event keeps its verified state until this run has checked it again.
                    .on_conflict_do_update(
                        index_elements=["organisation_id", "company_id", "event_key"],
                        set_={"last_seen_at": func.now()},
                    )
                )

        return self._step(
            "AG-006",
            str(lead.company_id),
            {
                "companyId": str(lead.company_id),
                "domain": lead.domain,
                "signalTypes": types,
                "lookbackDays": self._snapshot.max_signal_days,
                "asOf": self._snapshot.as_of.isoformat(),
                "limit": limit,
            },
            check=check,
            save=save,
        )

    # --- Matching and scoring --------------------------------------------------------------------

    def _match(self, lead: Lead, signal_ids: list[uuid.UUID], approved: set[str]) -> list[dict[str, Any]] | None:
        with self._store.reading() as session:
            signals = [
                {
                    "signalId": str(s.id),
                    "type": s.type,
                    "title": s.title,
                    "description": s.description,
                    "eventDate": s.event_date.isoformat() if s.event_date else None,
                    "evidenceIds": [str(e.id) for e in _signal_evidence(session, s)],
                }
                for s in session.scalars(
                    select(t.BuyingSignal).where(t.BuyingSignal.id.in_(signal_ids)).order_by(t.BuyingSignal.id)
                )
            ]
            services = capability_records(session, self._snapshot.capability_version_id)
        signal_evidence = {s["signalId"]: {str(i) for i in s["evidenceIds"] or []} for s in signals}
        service_evidence = {s["serviceId"]: set(s["evidenceIds"]) for s in services if s["serviceId"] in approved}

        def check(out: dict[str, Any]) -> list[str]:
            problems, pairs = [], set()
            for i, m in enumerate(out["matches"]):
                pair, cited = (m["signalId"], m["serviceId"]), set(m["evidenceIds"])
                if pair in pairs:
                    problems.append(f"matches[{i}] repeats an earlier match")
                pairs.add(pair)
                if m["signalId"] not in signal_evidence:
                    problems.append(f"matches[{i}].signalId is not a verified signal")
                elif not cited & signal_evidence[m["signalId"]]:
                    problems.append(f"matches[{i}] must cite the signal's evidence")
                if m["serviceId"] not in service_evidence:
                    problems.append(f"matches[{i}].serviceId is not an approved service")
                elif not cited & service_evidence[m["serviceId"]]:
                    problems.append(f"matches[{i}] must cite the service's evidence")
            if not out["matches"] and not out["noMatchReason"]:
                problems.append("noMatchReason is needed when there is no match")
            return problems

        out = self._step(
            "AG-008",
            str(lead.company_id),
            {
                "companyId": str(lead.company_id),
                "verifiedSignalIds": [s["signalId"] for s in signals],
                "verifiedEvidenceIds": sorted(set().union(*signal_evidence.values())),
                "capabilityVersionId": str(self._snapshot.capability_version_id),
                "objective": self._snapshot.objective,
            },
            records={"signals": signals},
            check=check,
        )
        return None if out is None else out["matches"]

    def _enrich(self, lead: Lead, matches: list[dict[str, Any]]) -> t.Contact | None:
        """The optional agents side by side. If one fails, the opportunities are scored without it."""
        enabled = self._snapshot.optional_agents if matches else []
        with ThreadPoolExecutor(2, thread_name_prefix="optional") as pool:
            contacts = pool.submit(self._contacts, lead, matches) if "AG-007" in enabled else None
            services = list(dict.fromkeys(m["serviceId"] for m in matches)) if "AG-010" in enabled else []
            others = [pool.submit(self._competitors, lead, service_id) for service_id in services]
        for other in others:
            other.result()
        return contacts.result() if contacts else None

    def _contacts(self, lead: Lead, matches: list[dict[str, Any]]) -> t.Contact | None:
        limit = 5

        def check(out: dict[str, Any]) -> list[str]:
            problems = [] if len(out["contacts"]) <= limit else [f"at most {limit} contacts are allowed"]
            with self._store.reading() as session:
                for i, person in enumerate(out["contacts"]):
                    found = session.scalars(
                        select(t.Evidence).where(t.Evidence.id.in_(as_ids(person["evidenceIds"])))
                    ).all()
                    if private_text(*[v for v in person.values() if isinstance(v, str)]):
                        problems.append(f"contacts[{i}] may not hold an e-mail address or phone number")
                    if person["name"] and not any(person["name"] in e.excerpt for e in found):
                        problems.append(f"contacts[{i}].name is not in its evidence; return the role only")
                    url = person["professionalProfileUrl"]
                    if url and url not in {e.canonical_uri for e in found}:
                        problems.append(f"contacts[{i}].professionalProfileUrl is not in its evidence")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            for person in out["contacts"]:
                sources = session.scalars(
                    select(t.Evidence)
                    .where(t.Evidence.id.in_(as_ids(person["evidenceIds"])))
                    .order_by(t.Evidence.published_at.desc().nulls_last())
                ).all()
                newest = sources[0] if sources else None
                # A name is kept only while its page is recent. An old page still shows that the role exists.
                current = (
                    person["name"] is not None
                    and newest is not None
                    and newest.published_at is not None
                    and (self._as_of - newest.published_at).days <= CONTACT_DAYS
                )
                self._save_contact(session, lead.company_id, person, newest, current)

        self._step(
            "AG-007",
            str(lead.company_id),
            {
                "companyId": str(lead.company_id),
                "serviceIds": list(dict.fromkeys(m["serviceId"] for m in matches)),
                "opportunityContext": matches[0]["matchingReason"],
                "limit": limit,
            },
            check=check,
            save=save,
        )
        with self._store.reading() as session:
            return session.scalars(
                select(t.Contact)
                .where(t.Contact.company_id == lead.company_id, t.Contact.evidence_id.is_not(None))
                .order_by(t.Contact.status.desc(), t.Contact.updated_at.desc(), t.Contact.id)  # VERIFIED first
                .limit(1)
            ).first()

    def _save_contact(
        self, session: Session, company_id: uuid.UUID, person: dict[str, Any], source: t.Evidence | None, current: bool
    ) -> None:
        lock(session, self._organisation_id, f"contacts:{company_id}")
        same = [t.Contact.designation == person["designation"]]
        if person["professionalProfileUrl"]:
            same.append(t.Contact.professional_profile_url == person["professionalProfileUrl"])
        row = session.scalars(select(t.Contact).where(t.Contact.company_id == company_id, or_(*same))).first()
        if row is None:
            row = t.Contact(organisation_id=self._organisation_id, company_id=company_id)
            session.add(row)
        row.designation, row.evidence_id = person["designation"], source.id if source else None
        row.name = person["name"] if current else None
        row.professional_profile_url = person["professionalProfileUrl"] if current else None
        row.status = "VERIFIED" if current else "ROLE_ONLY"
        row.verified_at = datetime.now(UTC) if current else None
        session.flush()

    def _competitors(self, lead: Lead, service_id: str) -> None:
        def check(out: dict[str, Any]) -> list[str]:
            problems = []
            with self._store.reading() as session:
                for i, vendor in enumerate(out["vendors"]):
                    texts = session.scalars(
                        select(t.Evidence.excerpt).where(t.Evidence.id.in_(as_ids(vendor["evidenceIds"])))
                    ).all()
                    if vendor["relationship"] == "DOCUMENTED" and not any(vendor["name"] in x for x in texts):
                        problems.append(f"vendors[{i}] is DOCUMENTED, but its evidence does not name it")
            for i, item in enumerate(out["differentiators"]):
                if item["kind"] == "FACT" and not item["evidenceIds"]:
                    problems.append(f"differentiators[{i}] is a FACT and needs evidence")
            return problems

        self._step(
            "AG-010",
            f"{lead.company_id}:{service_id}",
            {"companyId": str(lead.company_id), "serviceId": service_id, "objective": self._snapshot.objective},
            records={"companyName": self._company_name(lead.company_id)},
            check=check,
        )

    def _company_name(self, company_id: uuid.UUID) -> str:
        with self._store.reading() as session:
            return session.get_one(t.Company, company_id).legal_name

    def _score(self, lead: Lead, match: dict[str, Any], contact: t.Contact | None) -> bool:
        snap = self._snapshot
        signal_id, service_id = uuid.UUID(match["signalId"]), uuid.UUID(match["serviceId"])
        with self._store.reading() as session:
            signal = session.get_one(t.BuyingSignal, signal_id)
            sources = _signal_evidence(session, signal)
            config = session.get_one(t.ScoringConfig, snap.scoring_config_id)
            prepared = prepare_factors(
                company=session.get_one(t.Company, lead.company_id),
                employees=lead.employees,
                company_evidence=lead.evidence_ids,
                signal=signal,
                signal_evidence=sources,
                match=match,
                profile=snap.profile,
                as_of=snap.as_of.date(),
                max_days=snap.max_signal_days,
                contact=contact,
            )
        evidence_ids = sorted({str(i) for f in prepared for i in f.evidence_ids})
        ceilings = {f.factor.value: f for f in prepared}

        def check(out: dict[str, Any]) -> list[str]:
            """The agent may lower a factor or call it unknown. It may never raise one."""
            problems = []
            for f in out["factors"]:
                top, value = ceilings[f["factor"]].value, f["value"]
                if value is None:
                    continue
                if top is None or value > top:
                    problems.append(f"{f['factor']} may not be above the prepared value {top}")
                if value % 5:
                    problems.append(f"{f['factor']} must be in steps of 5")
                if not f["evidenceIds"]:
                    problems.append(f"{f['factor']} needs evidence")
            return problems

        def save(session: Session, out: dict[str, Any], task_id: uuid.UUID) -> None:
            self._save_opportunity(session, lead, match, out, sorted(evidence_ids))

        out = self._step(
            "AG-009",
            f"{lead.company_id}:{signal_id}:{service_id}",
            {
                "companyId": str(lead.company_id),
                "signalId": str(signal_id),
                "serviceId": str(service_id),
                "scoringConfigVersionId": str(snap.scoring_config_id),
                "evidenceIds": evidence_ids,
                "factors": [f.as_json() for f in prepared],
            },
            records={"anchors": config.anchors, "weights": config.weights},
            check=check,
            save=save,
        )
        return out is not None

    def _save_opportunity(
        self, session: Session, lead: Lead, match: dict[str, Any], out: dict[str, Any], evidence_ids: list[str]
    ) -> None:
        snap = self._snapshot
        signal_id, service_id = uuid.UUID(match["signalId"]), uuid.UUID(match["serviceId"])
        run = session.get_one(t.AgentExecution, self._store.execution_id)
        config = session.get_one(t.ScoringConfig, snap.scoring_config_id)
        result = calculate(
            {Factor(f["factor"]): f["value"] for f in out["factors"]},
            evidence_gate(session, lead.company_id, signal_id, service_id, run),
            weights={Factor(k): v for k, v in config.weights.items()},
        )
        agreed = (out["score"], out["classification"], out["evidenceGatePassed"]) == (
            float(result.score),
            result.tier.value,
            result.gate_passed,
        )
        content = {
            "rationale": match["matchingReason"],
            "assumptions": match["unverifiedAssumptions"],
        }
        opportunity_id = session.execute(
            insert(t.Opportunity)
            .values(
                organisation_id=self._organisation_id,
                company_id=lead.company_id,
                signal_id=signal_id,
                service_id=service_id,
                **content,
            )
            .on_conflict_do_update(
                index_elements=["organisation_id", "company_id", "signal_id", "service_id"],
                set_=content | {"version": t.Opportunity.version + 1, "updated_at": func.now()},
            )
            .returning(t.Opportunity.id)
        ).scalar_one()
        score = t.OpportunityScore(
            organisation_id=self._organisation_id,
            opportunity_id=opportunity_id,
            scoring_config_id=config.id,
            factors={
                "factors": out["factors"],
                "weights": config.weights,
                "proposedSolution": match["proposedSolution"],
                "potentialValue": match["potentialBusinessValue"],
                "recommendedAction": out["recommendedAction"],
            },
            score=result.score,
            coverage=result.coverage,
            gate_passed=result.gate_passed,
            tier=result.tier.value,
            explanation=out["explanation"] if agreed else "The score was recalculated by the fixed formula.",
            execution_id=run.id,
        )
        session.add(score)
        session.flush()
        session.execute(
            update(t.Opportunity).where(t.Opportunity.id == opportunity_id).values(current_score_id=score.id)
        )
        session.execute(delete(t.OpportunityEvidence).where(t.OpportunityEvidence.opportunity_id == opportunity_id))
        for evidence_id in evidence_ids:
            session.add(
                t.OpportunityEvidence(
                    organisation_id=self._organisation_id,
                    opportunity_id=opportunity_id,
                    evidence_id=uuid.UUID(evidence_id),
                )
            )
        session.execute(
            insert(t.OpportunityCampaign)
            .values(organisation_id=self._organisation_id, opportunity_id=opportunity_id, campaign_id=snap.campaign_id)
            .on_conflict_do_nothing()
        )
        if not agreed:
            add_event(session, run, "PROGRESS", "RUNNING", "The agent's score was wrong and was recalculated")
        add_event(
            session,
            run,
            "OPPORTUNITY_CREATED",
            result.tier.value,
            f"Opportunity saved with score {result.score}",
            opportunityId=str(opportunity_id),
        )

    def _set_lead_status(self, lead: Lead) -> None:
        with self._store.transaction() as session:
            qualified = session.scalars(
                select(t.OpportunityScore.id)
                .join(t.Opportunity, t.Opportunity.id == t.OpportunityScore.opportunity_id)
                .where(
                    t.Opportunity.company_id == lead.company_id,
                    t.OpportunityScore.execution_id == self._store.execution_id,
                    t.OpportunityScore.tier.in_((Tier.HOT, Tier.WARM, Tier.COLD)),
                )
            ).first()
            session.execute(
                update(t.Lead)
                .where(
                    t.Lead.campaign_id == self._snapshot.campaign_id,
                    t.Lead.company_id == lead.company_id,
                    t.Lead.status != "DISQUALIFIED",
                )
                .values(status="QUALIFIED" if qualified else "NEEDS_RESEARCH")
            )


def _read_snapshot(raw: dict[str, Any]) -> Snapshot:
    return Snapshot(
        campaign_id=uuid.UUID(raw["campaignId"]),
        objective=raw["objective"],
        icp_id=uuid.UUID(raw["icpId"]),
        profile=raw["profile"],
        capability_version_id=uuid.UUID(raw["capabilityVersionId"]),
        scoring_config_id=uuid.UUID(raw["scoringConfigId"]),
        max_companies=raw["maxCompanies"],
        as_of=datetime.fromisoformat(raw["asOf"]),
        max_signal_days=raw["maxSignalDays"],
        optional_agents=raw.get("optionalAgents", []),
        picked=raw.get("picked", []),
    )


def _signal_evidence(session: Session, signal: t.BuyingSignal) -> list[t.Evidence]:
    return list(
        session.scalars(
            select(t.Evidence)
            .join(t.ClaimEvidence, t.ClaimEvidence.evidence_id == t.Evidence.id)
            .where(t.ClaimEvidence.claim_id == signal.claim_id, t.ClaimEvidence.relation == "SUPPORTS")
            .order_by(t.Evidence.id)
        )
    )


def normal_domain(value: str | None) -> str | None:
    if not value:
        return None
    domain = value.strip().lower().removeprefix("https://").removeprefix("www.").split("/")[0].rstrip(".")
    return domain if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", domain) else None
