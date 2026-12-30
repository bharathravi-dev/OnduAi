"""Tools that read our own records: approved services, saved evidence and the score calculator."""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import policy
from app.db import tenant_session
from app.knowledge.index import KnowledgeIndex
from app.models import tables as t
from app.schemas.contracts import RunMode
from app.services.opportunity import evidence_gate
from app.services.scoring import Factor, calculate
from app.tools import contracts as c


class InternalAdapter:
    name = "internal"
    modes = frozenset(RunMode)
    allowed_domains: frozenset[str] = frozenset()
    reads_elsewhere = False
    tools = frozenset(
        {
            "get_capability_profile",
            "search_knowledge_base",
            "verify_source",
            "calculate_opportunity_score",
            "read_opportunity",
            "generate_outreach",
            "read_watchlist",
            "read_feedback",
            "read_scoring_config",
            "read_policy",
            "read_approval_status",
        }
    )

    def __init__(self, engine: Engine, index: KnowledgeIndex):
        self._engine, self._index = engine, index

    def run(self, ctx: c.TaskContext, tool: str, args: Any) -> c.AdapterResult:
        if tool == "search_knowledge_base":
            return self._search(ctx, args)
        tools: dict[str, Callable[[Session, t.AgentExecution, Any], c.AdapterResult]] = {
            "get_capability_profile": _capabilities,
            "verify_source": _verify,
            "calculate_opportunity_score": _score,
            "read_opportunity": _opportunity,
            "generate_outreach": _outreach,
            "read_watchlist": _watchlist,
            "read_feedback": _feedback,
            "read_scoring_config": _scoring_config,
            "read_policy": _policy,
            "read_approval_status": _approval,
        }
        with tenant_session(self._engine, ctx.organisation_id) as session:
            return tools[tool](session, session.get_one(t.AgentExecution, ctx.execution_id), args)

    def _search(self, ctx: c.TaskContext, args: c.KnowledgeArgs) -> c.AdapterResult:
        with tenant_session(self._engine, ctx.organisation_id) as session:
            run = session.get_one(t.AgentExecution, ctx.execution_id)
            _same_version(run, "capabilityVersionId", args.capability_version_id)
            chosen = [uuid.UUID(i) for i in run.snapshot.get("input", {}).get("documentIds", [])]
        data, sources = [], []
        for hit in self._index.search(ctx.organisation_id, args.query, args.limit, chosen):
            key = str(hit.chunk.id)
            data.append(
                {
                    "document": hit.title,
                    "headings": hit.chunk.heading_path,
                    "excerpt": hit.chunk.excerpt,
                    "score": round(hit.score, 3),
                    "source": key,
                }
            )
            sources.append(
                c.Source(
                    key=key,
                    uri=f"document://{hit.chunk.document_id}#chunk-{hit.chunk.chunk_no}",
                    title=hit.title,
                    source_type="INTERNAL_DOCUMENT",
                    excerpt=hit.chunk.excerpt,
                    content_hash=hit.chunk.content_hash,
                    document_id=hit.chunk.document_id,
                )
            )
        return c.AdapterResult(data, sources)


def _capabilities(session: Session, run: t.AgentExecution, args: c.CapabilityProfileArgs) -> c.AdapterResult:
    _same_version(run, "capabilityVersionId", args.capability_version_id)
    services = capability_records(session, args.capability_version_id)
    return c.AdapterResult(services, evidence_ids=[uuid.UUID(i) for s in services for i in s["evidenceIds"]])


def capability_records(session: Session, version_id: uuid.UUID) -> list[dict[str, Any]]:
    links: dict[uuid.UUID, list[str]] = {}
    rows = session.execute(
        select(t.CapabilityEvidence.capability_id, t.Evidence.id)
        .join(t.Evidence, t.Evidence.id == t.CapabilityEvidence.evidence_id)
        .where(t.Evidence.permission_status == "ALLOWED")
        .order_by(t.Evidence.id)
    )
    for capability_id, evidence_id in rows:
        links.setdefault(capability_id, []).append(str(evidence_id))
    services = session.scalars(
        select(t.Capability)
        .join(t.CapabilityVersion, t.CapabilityVersion.id == t.Capability.capability_version_id)
        .where(t.CapabilityVersion.id == version_id, t.CapabilityVersion.status != "DRAFT")
        .order_by(t.Capability.service_key)
    )
    return [
        {
            "serviceId": str(s.id),
            "serviceName": s.name,
            "description": s.description,
            "targetIndustries": s.industries,
            "technologies": s.technologies,
            "businessProblemsSolved": s.problems,
            "caseStudyReferences": [str(i) for i in s.case_study_refs],
            "evidenceIds": links.get(s.id, []),
        }
        for s in services
    ]


def _verify(session: Session, run: t.AgentExecution, args: c.VerifySourceArgs) -> c.AdapterResult:
    claim = session.get(t.Claim, args.claim_id)
    if claim is None or claim.execution_id != run.id:
        raise c.ToolError("VALIDATION_ERROR", "The claim is not part of this run")
    rows = session.scalars(select(t.Evidence).where(t.Evidence.id.in_(args.evidence_ids)).order_by(t.Evidence.id)).all()
    if len(rows) != len(set(args.evidence_ids)):
        raise c.ToolError("VALIDATION_ERROR", "Some evidence does not exist")
    company = session.get(t.Company, claim.company_id) if claim.company_id else None
    data = [
        {
            "evidenceId": str(e.id),
            "title": e.title,
            "publisher": e.publisher,
            "sourceType": e.source_type,
            "publishedAt": e.published_at.isoformat() if e.published_at else None,
            "excerpt": e.excerpt if e.permission_status == "ALLOWED" else None,
            "permitted": e.permission_status == "ALLOWED",
            "companyOwnSite": company is not None and e.publisher == company.canonical_domain,
            "sameContentAs": [str(o.id) for o in rows if o.content_hash == e.content_hash and o.id != e.id],
        }
        for e in rows
    ]
    return c.AdapterResult({"claim": claim.text, "sources": data}, evidence_ids=[e.id for e in rows])


def _score(session: Session, run: t.AgentExecution, args: c.ScoreArgs) -> c.AdapterResult:
    _same_version(run, "scoringConfigId", args.scoring_config_version_id)
    config = session.get_one(t.ScoringConfig, args.scoring_config_version_id)
    try:
        result = calculate(
            {Factor(f.factor): f.value for f in args.factors},
            evidence_gate(session, args.company_id, args.signal_id, args.service_id, run),
            weights={Factor(k): v for k, v in config.weights.items()},
        )
    except ValueError as exc:
        raise c.ToolError("VALIDATION_ERROR", str(exc)) from exc
    return c.AdapterResult(
        {
            "score": float(result.score),
            "classification": result.tier.value,
            "coverage": float(result.coverage),
            "evidenceGatePassed": result.gate_passed,
        }
    )


def _opportunity(session: Session, run: t.AgentExecution, args: c.OpportunityArgs) -> c.AdapterResult:
    _same_input(run, "opportunityId", args.opportunity_id)
    data, evidence_ids = opportunity_record(session, args.opportunity_id)
    return c.AdapterResult(data, evidence_ids=evidence_ids)


def opportunity_record(session: Session, opportunity_id: uuid.UUID) -> tuple[dict[str, Any], list[uuid.UUID]]:
    opportunity = session.get_one(t.Opportunity, opportunity_id)
    signal = session.get_one(t.BuyingSignal, opportunity.signal_id)
    service = session.get_one(t.Capability, opportunity.service_id)
    evidence = session.scalars(
        select(t.Evidence)
        .join(t.OpportunityEvidence, t.OpportunityEvidence.evidence_id == t.Evidence.id)
        .where(
            t.OpportunityEvidence.opportunity_id == opportunity.id,
            t.Evidence.permission_status == "ALLOWED",
            t.Evidence.source_type != "PROFESSIONAL_PROFILE",  # a message says nothing about a person's page
        )
        .order_by(t.Evidence.id)
    ).all()
    data = {
        "opportunityId": str(opportunity.id),
        "companyName": session.get_one(t.Company, opportunity.company_id).legal_name,
        "signal": {
            "type": signal.type,
            "title": signal.title,
            "eventDate": signal.event_date.isoformat() if signal.event_date else None,
            "status": signal.status,
        },
        "service": {"serviceId": str(service.id), "name": service.name, "description": service.description},
        "evidence": [{"evidenceId": str(e.id), "title": e.title, "excerpt": e.excerpt} for e in evidence],
    }
    return data, [e.id for e in evidence]


def _outreach(session: Session, run: t.AgentExecution, args: c.OutreachArgs) -> c.AdapterResult:
    """A plain text from saved records. The agent may improve the wording; nothing is sent."""
    _same_input(run, "opportunityId", args.opportunity_id)
    _same_input(run, "channel", args.channel)
    data, evidence_ids = opportunity_record(session, args.opportunity_id)
    company, signal, service = data["companyName"], data["signal"], data["service"]
    purpose = run.snapshot.get("purpose", "FIRST_MESSAGE")
    notice = f"this public notice about {company}: “{signal['title']}”"
    if purpose == "FOLLOW_UP":
        text = (
            f"Hello,\n\nI wrote to you about {notice}. I am following up once, in case my message was missed.\n\n"
            f"What we do: {service['description']}\n\nIs this a topic for you now, or should I ask at another time?"
            "\n\nKind regards"
        )
    elif purpose == "MEETING_REQUEST":
        text = (
            f"Hello,\n\nThank you for your reply. To follow {notice}, I suggest a call of 30 minutes.\n\n"
            f"We could cover: your plans and their timing, where help with {service['name'].lower()} would be useful, "
            "and what a sensible first step is.\n\nWhich two or three times would suit you?\n\nKind regards"
        )
    else:
        text = (
            f"Hello,\n\nI read {notice}. "
            f"Is outside help with {service['name'].lower()} something you are considering?\n\n"
            f"What we do: {service['description']}\n\nWould a short call to compare notes be useful?\n\nKind regards"
        )
    lead = {"FOLLOW_UP": "Following up on", "MEETING_REQUEST": "A time to talk about"}.get(purpose, "A question about")
    subject = f"{lead} “{signal['title']}”"[:150] if args.channel == "EMAIL_DRAFT" else None
    return c.AdapterResult({"subject": subject, "body": text}, evidence_ids=evidence_ids)


def _watchlist(session: Session, run: t.AgentExecution, args: c.WatchlistArgs) -> c.AdapterResult:
    _same_input(run, "watchlistId", args.watchlist_id)
    watch = session.get_one(t.Watchlist, args.watchlist_id)
    company = session.get_one(t.Company, watch.company_id)
    return c.AdapterResult(
        {
            "companies": [
                {
                    "companyId": str(company.id),
                    "name": company.legal_name,
                    "domain": company.canonical_domain,
                    "geography": company.geography,
                }
            ],
            "lastSuccessAt": watch.last_success_at.isoformat() if watch.last_success_at else None,
        }
    )


def _feedback(session: Session, run: t.AgentExecution, args: c.FeedbackArgs) -> c.AdapterResult:
    _same_input(run, "campaignId", args.campaign_id)
    wanted = [uuid.UUID(i) for i in run.snapshot["input"]["feedbackIds"]]
    rows = session.execute(
        select(t.Feedback, t.OpportunityScore, t.BuyingSignal.type, t.Capability.name)
        .join(t.OpportunityScore, t.OpportunityScore.id == t.Feedback.score_version_id)
        .join(t.Opportunity, t.Opportunity.id == t.Feedback.opportunity_id)
        .join(t.BuyingSignal, t.BuyingSignal.id == t.Opportunity.signal_id)
        .join(t.Capability, t.Capability.id == t.Opportunity.service_id)
        .where(t.Feedback.id.in_(wanted))
        .order_by(t.Feedback.created_at, t.Feedback.id)
        .limit(args.limit)
    )
    return c.AdapterResult(
        [
            {
                "feedbackId": str(f.id),
                "outcome": f.outcome,
                "notes": f.notes,
                "score": float(score.score),
                "tier": score.tier,
                "signalType": kind,
                "service": service,
            }
            for f, score, kind, service in rows
        ]
    )


def _scoring_config(session: Session, run: t.AgentExecution, args: c.VersionArgs) -> c.AdapterResult:
    _same_input(run, "scoringConfigVersionId", args.version_id)
    config = session.get_one(t.ScoringConfig, args.version_id)
    return c.AdapterResult({"version": config.version_no, "weights": config.weights, "anchors": config.anchors})


def _policy(session: Session, run: t.AgentExecution, args: c.VersionArgs) -> c.AdapterResult:
    _same_input(run, "policyVersionId", args.version_id)
    return c.AdapterResult({"version": policy.VERSION, "rules": policy.RULES})


def _approval(session: Session, run: t.AgentExecution, args: c.ApprovalArgs) -> c.AdapterResult:
    _same_input(run, "approvalId", args.approval_id)
    row = session.get_one(t.Approval, args.approval_id)
    return c.AdapterResult(
        {"decision": row.status, "revisionHash": row.revision_hash, "expiresAt": row.expires_at.isoformat()}
    )


def _same_input(run: t.AgentExecution, key: str, given: Any) -> None:
    """These agents work on one record. They may not read another one."""
    if run.snapshot.get("input", {}).get(key) != str(given):
        raise c.ToolError("POLICY_DENIED", "This run is about another record")


def _same_version(run: t.AgentExecution, key: str, given: uuid.UUID | None) -> None:
    if run.snapshot[key] != (str(given) if given else None):
        raise c.ToolError("POLICY_DENIED", "This run was approved with another version")
