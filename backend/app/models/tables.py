"""The relational model (specification section 10.1, with the additions listed in ADR-0003)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    CreatedAt,
    Entity,
    Json,
    Tenant,
    Timestamps,
    When,
    between,
    one_of,
    owned,
    ref,
)

ID = uuid.UUID
Score = Numeric(6, 2)
Cost = Numeric(12, 6)
EMPTY_ARRAY = text("'{}'")
EMPTY_OBJECT = text("'{}'::jsonb")
EMPTY_LIST = text("'[]'::jsonb")


def text_list() -> Mapped[list[str]]:
    return mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)


class Organisation(Timestamps, Base):
    __tablename__ = "organisations"
    __table_args__ = (one_of("mode", "FIXTURE", "LIVE"),)
    id: Mapped[ID] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"))
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    mode: Mapped[str]
    policy_version: Mapped[str]


class User(Entity, Timestamps, Base):
    __tablename__ = "users"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "oidc_subject"), one_of("role", "ADMIN", "SALES", "VIEWER")
    )
    oidc_subject: Mapped[str]
    display_name: Mapped[str]
    email: Mapped[str | None]
    role: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=text("true"))


# --- Knowledge ---------------------------------------------------------------------------------


class KnowledgeDocument(Entity, Timestamps, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "content_hash"),
        one_of("permission_status", "ALLOWED", "REVOKED", "RESTRICTED"),
        one_of("status", "DRAFT", "APPROVED", "REVOKED"),
    )
    title: Mapped[str]
    source_uri: Mapped[str]
    storage_key: Mapped[str | None]
    content_hash: Mapped[str]
    permission_status: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="DRAFT")
    version: Mapped[int] = mapped_column(server_default="1")


class KnowledgeChunk(Entity, Timestamps, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = owned(
        ref("document_id", "knowledge_documents", ondelete="CASCADE"),
        UniqueConstraint("document_id", "chunk_no"),
        Index(None, "document_id"),
        one_of("index_status", "PENDING", "INDEXED", "FAILED", "REMOVED"),
    )
    document_id: Mapped[ID]
    chunk_no: Mapped[int]
    excerpt: Mapped[str]
    content_hash: Mapped[str]
    index_status: Mapped[str] = mapped_column(server_default="PENDING")
    heading_path: Mapped[list[str]] = text_list()
    token_count: Mapped[int]
    embedding_version: Mapped[str | None]


class IndexOutbox(Entity, Timestamps, Base):
    __tablename__ = "index_outbox"
    __table_args__ = owned(
        ref("document_id", "knowledge_documents", ondelete="CASCADE"),
        one_of("operation", "UPSERT", "DELETE"),
        one_of("status", "PENDING", "DONE", "FAILED"),
        Index("ix_index_outbox_ready", "run_after", postgresql_where=text("status = 'PENDING'")),
    )
    document_id: Mapped[ID]
    operation: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="PENDING")
    attempts: Mapped[int] = mapped_column(server_default="0")
    run_after: Mapped[When] = mapped_column(server_default=text("now()"))
    last_error: Mapped[str | None]


class CapabilityVersion(Entity, Timestamps, Base):
    __tablename__ = "capability_versions"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "version_no"),
        ref("approved_by", "users"),
        one_of("status", "DRAFT", "APPROVED", "SUPERSEDED"),
        CheckConstraint("status = 'DRAFT' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)", "approval"),
    )
    version_no: Mapped[int]
    status: Mapped[str] = mapped_column(server_default="DRAFT")
    approved_by: Mapped[ID | None]
    approved_at: Mapped[When | None]


class Capability(Entity, Timestamps, Base):
    __tablename__ = "capabilities"
    __table_args__ = owned(
        ref("capability_version_id", "capability_versions"),
        UniqueConstraint("capability_version_id", "name"),
        UniqueConstraint("capability_version_id", "service_key"),
    )
    capability_version_id: Mapped[ID]
    service_key: Mapped[str]  # stays the same across versions, so opportunities can be deduplicated
    name: Mapped[str]
    description: Mapped[str]
    industries: Mapped[list[str]] = text_list()
    technologies: Mapped[list[str]] = text_list()
    problems: Mapped[list[str]] = text_list()
    case_study_refs: Mapped[list[ID]] = mapped_column(ARRAY(Uuid), server_default=EMPTY_ARRAY)


class CustomerProfile(Entity, Timestamps, Base):
    __tablename__ = "customer_profiles"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "name", "version_no"),
        ref("approved_by", "users"),
        one_of("status", "DRAFT", "APPROVED", "SUPERSEDED"),
        CheckConstraint("status = 'DRAFT' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)", "approval"),
    )
    version_no: Mapped[int]
    name: Mapped[str]
    profile: Mapped[Json]
    status: Mapped[str] = mapped_column(server_default="DRAFT")
    approved_by: Mapped[ID | None]
    approved_at: Mapped[When | None]


class ScoringConfig(Entity, Timestamps, Base):
    __tablename__ = "scoring_configs"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "version_no"),
        ref("approved_by", "users"),
        one_of("status", "DRAFT", "APPROVED", "SUPERSEDED"),
        CheckConstraint(
            "(weights->>'SERVICE_MATCH')::int + (weights->>'SIGNAL_STRENGTH')::int"
            " + (weights->>'ICP_MATCH')::int + (weights->>'URGENCY')::int"
            " + (weights->>'CONTACT_ACCESS')::int + (weights->>'EVIDENCE_QUALITY')::int IS NOT DISTINCT FROM 100",
            "weights_total",
        ),
    )
    version_no: Mapped[int]
    weights: Mapped[Json]
    anchors: Mapped[Json]
    recency: Mapped[Json]
    status: Mapped[str] = mapped_column(server_default="DRAFT")
    approved_by: Mapped[ID | None]


# --- Campaigns, companies and evidence ------------------------------------------------------------


class Campaign(Entity, Timestamps, Base):
    __tablename__ = "campaigns"
    __table_args__ = owned(
        ref("icp_id", "customer_profiles"),
        ref("capability_version_id", "capability_versions"),
        ref("scoring_config_id", "scoring_configs"),
        ref("created_by", "users"),
        one_of("status", "DRAFT", "ACTIVE", "ARCHIVED"),
        Index(None, "organisation_id", "status"),
        Index(None, "organisation_id", "created_at"),
    )
    name: Mapped[str]
    objective: Mapped[str]
    icp_id: Mapped[ID]
    capability_version_id: Mapped[ID]
    scoring_config_id: Mapped[ID]
    status: Mapped[str] = mapped_column(server_default="DRAFT")
    limits: Mapped[Json]
    created_by: Mapped[ID]


class Company(Entity, Timestamps, Base):
    __tablename__ = "companies"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "canonical_domain"),
        one_of("identity_status", "VERIFIED", "PENDING"),
        CheckConstraint("canonical_domain = lower(canonical_domain)", "domain_lower"),
    )
    canonical_domain: Mapped[str]
    legal_name: Mapped[str]
    industry: Mapped[str | None]
    geography: Mapped[str | None]
    identity_status: Mapped[str]
    aliases: Mapped[list[str]] = text_list()


class Lead(Entity, Timestamps, Base):
    __tablename__ = "leads"
    __table_args__ = owned(
        ref("campaign_id", "campaigns"),
        ref("company_id", "companies"),
        UniqueConstraint("campaign_id", "company_id"),
        one_of("status", "NEW", "QUALIFIED", "DISQUALIFIED", "NEEDS_RESEARCH"),
    )
    campaign_id: Mapped[ID]
    company_id: Mapped[ID]
    discovery_reason: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="NEW")


class Evidence(Entity, Timestamps, Base):
    __tablename__ = "evidence"
    __table_args__ = owned(
        ref("document_id", "knowledge_documents"),
        UniqueConstraint("organisation_id", "canonical_uri", "content_hash"),
        Index(None, "organisation_id", "retrieved_at"),
        one_of("permission_status", "ALLOWED", "REVOKED", "RESTRICTED"),
    )
    source_uri: Mapped[str]
    canonical_uri: Mapped[str]
    title: Mapped[str]
    publisher: Mapped[str | None]
    source_type: Mapped[str]
    source_adapter: Mapped[str]
    published_at: Mapped[When | None]
    retrieved_at: Mapped[When]
    excerpt: Mapped[str]
    content_hash: Mapped[str]
    permission_status: Mapped[str]
    document_id: Mapped[ID | None]


class CapabilityEvidence(Tenant, Base):
    __tablename__ = "capability_evidence"
    __table_args__ = (ref("capability_id", "capabilities", ondelete="CASCADE"), ref("evidence_id", "evidence"))
    capability_id: Mapped[ID] = mapped_column(primary_key=True)
    evidence_id: Mapped[ID] = mapped_column(primary_key=True)


# --- Runs -------------------------------------------------------------------------------------


class AgentRegistryEntry(Entity, Timestamps, Base):
    __tablename__ = "agent_registry"
    __table_args__ = owned(UniqueConstraint("organisation_id", "agent_code", "prompt_version"))
    agent_code: Mapped[str]
    prompt_version: Mapped[str]
    schema_version: Mapped[str]
    tool_allowlist: Mapped[list[str]] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))


class AgentExecution(Entity, Timestamps, Base):
    __tablename__ = "agent_executions"
    __table_args__ = owned(
        ref("campaign_id", "campaigns"),
        ref("parent_execution_id", "agent_executions"),
        ref("requested_by", "users"),
        UniqueConstraint("organisation_id", "idempotency_key"),
        one_of(
            "status",
            "QUEUED",
            "RUNNING",
            "WAITING_APPROVAL",
            "RETRYING",
            "COMPLETED",
            "PARTIAL",
            "FAILED",
            "CANCELLED",
        ),
        one_of("mode", "FIXTURE", "LIVE"),
        one_of("agent_mode", "NATIVE", "BMAD"),
        CheckConstraint("tool_calls_used >= 0 AND tokens_used >= 0 AND cost_used_usd >= 0", "usage"),
    )
    campaign_id: Mapped[ID | None]
    parent_execution_id: Mapped[ID | None]
    comparison_id: Mapped[ID | None] = mapped_column(index=True)
    requested_by: Mapped[ID]
    status: Mapped[str] = mapped_column(server_default="QUEUED")
    snapshot: Mapped[Json]
    idempotency_key: Mapped[str]
    request_hash: Mapped[str]
    budget: Mapped[Json]
    tool_calls_used: Mapped[int] = mapped_column(server_default="0")
    tokens_used: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cost_used_usd: Mapped[Decimal] = mapped_column(Cost, server_default="0")
    mode: Mapped[str]
    agent_mode: Mapped[str] = mapped_column(server_default="NATIVE")
    started_at: Mapped[When | None]
    finished_at: Mapped[When | None]
    cancel_requested_at: Mapped[When | None]


class AgentTask(Entity, Timestamps, Base):
    __tablename__ = "agent_tasks"
    __table_args__ = owned(
        ref("execution_id", "agent_executions"),
        UniqueConstraint("organisation_id", "execution_id", "id"),
        UniqueConstraint("execution_id", "agent_code", "branch_key"),
        one_of("status", "PENDING", "RUNNING", "RETRYING", "COMPLETED", "PARTIAL", "FAILED", "BLOCKED", "CANCELLED"),
    )
    execution_id: Mapped[ID]
    agent_code: Mapped[str]
    branch_key: Mapped[str] = mapped_column(server_default="")
    status: Mapped[str] = mapped_column(server_default="PENDING")
    attempt: Mapped[int] = mapped_column(server_default="0")
    tool_calls_used: Mapped[int] = mapped_column(server_default="0")
    input: Mapped[Json]
    output: Mapped[Json | None]
    error: Mapped[Json | None]
    deadline_at: Mapped[When | None]
    checkpoint_version: Mapped[int] = mapped_column(server_default="0")


class Job(Entity, Timestamps, Base):
    __tablename__ = "jobs"
    __table_args__ = owned(
        ref("task_id", "agent_tasks"),
        one_of("status", "READY", "LEASED", "DONE", "FAILED", "CANCELLED"),
        Index("ix_jobs_ready", "run_after", postgresql_where=text("status = 'READY'")),
        Index("ix_jobs_leased", "lease_expires_at", postgresql_where=text("status = 'LEASED'")),
        Index("uq_jobs_active_task", "task_id", unique=True, postgresql_where=text("status IN ('READY','LEASED')")),
    )
    task_id: Mapped[ID]
    run_after: Mapped[When] = mapped_column(server_default=text("now()"))
    lease_owner: Mapped[str | None]
    lease_expires_at: Mapped[When | None]
    fence_token: Mapped[int] = mapped_column(BigInteger, server_default="0")
    status: Mapped[str] = mapped_column(server_default="READY")


class AgentToolCall(Entity, CreatedAt, Base):
    __tablename__ = "agent_tool_calls"
    __table_args__ = owned(
        ref("task_id", "agent_tasks"),
        Index(None, "task_id", "created_at"),
        one_of("status", "SUCCEEDED", "FAILED", "DENIED"),
    )
    task_id: Mapped[ID]
    tool_name: Mapped[str]
    attempt: Mapped[int]
    request_hash: Mapped[str]
    status: Mapped[str]
    latency_ms: Mapped[int]
    token_count: Mapped[int | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Cost)
    error_code: Mapped[str | None]


class ExecutionEvent(Entity, CreatedAt, Base):
    __tablename__ = "execution_events"
    __table_args__ = owned(ref("execution_id", "agent_executions"), UniqueConstraint("execution_id", "seq"))
    execution_id: Mapped[ID]
    seq: Mapped[int] = mapped_column(BigInteger)
    event_type: Mapped[str]
    payload: Mapped[Json]


# --- Claims, signals and opportunities ----------------------------------------------------------


class Claim(Entity, Timestamps, Base):
    __tablename__ = "claims"
    __table_args__ = owned(
        ref("company_id", "companies"),
        ref("execution_id", "agent_executions"),
        Index(None, "company_id", "verification_status"),
        one_of("claim_kind", "FACT", "HYPOTHESIS"),
        one_of("verification_status", "UNVERIFIED", "PARTIALLY_VERIFIED", "VERIFIED", "CONTRADICTED"),
        between("confidence", 0, 1),
    )
    company_id: Mapped[ID | None]
    execution_id: Mapped[ID]
    text: Mapped[str]
    claim_kind: Mapped[str]
    verification_status: Mapped[str] = mapped_column(server_default="UNVERIFIED")
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    verified_at: Mapped[When | None]
    verifier_version: Mapped[str | None]


class ClaimEvidence(Tenant, Base):
    __tablename__ = "claim_evidence"
    __table_args__ = (
        ref("claim_id", "claims", ondelete="CASCADE"),
        ref("evidence_id", "evidence"),
        one_of("relation", "SUPPORTS", "CONTRADICTS"),
    )
    claim_id: Mapped[ID] = mapped_column(primary_key=True)
    evidence_id: Mapped[ID] = mapped_column(primary_key=True)
    relation: Mapped[str] = mapped_column(primary_key=True)


class BuyingSignal(Entity, Timestamps, Base):
    __tablename__ = "buying_signals"
    __table_args__ = owned(
        ref("company_id", "companies"),
        ref("claim_id", "claims"),
        UniqueConstraint("organisation_id", "company_id", "event_key"),
        Index(None, "organisation_id", "event_date"),
        one_of(
            "type",
            "FUNDING",
            "HIRING",
            "TECHNOLOGY",
            "EXPANSION",
            "PROCUREMENT",
            "TRANSFORMATION",
            "LEADERSHIP",
            "PUBLIC_RISK",
            "OTHER",
        ),
        one_of("status", "PENDING", "VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONTRADICTED", "STALE"),
        between("strength", 0, 100),
    )
    company_id: Mapped[ID]
    event_key: Mapped[str]
    type: Mapped[str]
    title: Mapped[str]
    description: Mapped[str]
    event_date: Mapped[date | None]
    first_seen_at: Mapped[When] = mapped_column(server_default=text("now()"))
    last_seen_at: Mapped[When] = mapped_column(server_default=text("now()"))
    strength: Mapped[Decimal | None] = mapped_column(Score)
    claim_id: Mapped[ID]
    status: Mapped[str] = mapped_column(server_default="PENDING")


class Contact(Entity, Timestamps, Base):
    __tablename__ = "contacts"
    __table_args__ = owned(
        ref("company_id", "companies"),
        ref("evidence_id", "evidence"),
        Index(
            "uq_contacts_profile",
            "company_id",
            "professional_profile_url",
            unique=True,
            postgresql_where=text("professional_profile_url IS NOT NULL"),
        ),
        one_of("status", "ROLE_ONLY", "VERIFIED", "STALE"),
        CheckConstraint("name IS NULL OR evidence_id IS NOT NULL", "named_needs_evidence"),
    )
    company_id: Mapped[ID]
    name: Mapped[str | None]
    designation: Mapped[str]
    professional_profile_url: Mapped[str | None]
    evidence_id: Mapped[ID | None]
    verified_at: Mapped[When | None]
    status: Mapped[str] = mapped_column(server_default="ROLE_ONLY")


class Opportunity(Entity, Timestamps, Base):
    __tablename__ = "opportunities"
    __table_args__ = owned(
        ref("company_id", "companies"),
        ref("signal_id", "buying_signals"),
        ref("service_id", "capabilities"),
        UniqueConstraint("organisation_id", "company_id", "signal_id", "service_id"),
        # The current score must be a score of this same opportunity.
        ForeignKeyConstraint(
            ["organisation_id", "id", "current_score_id"],
            ["opportunity_scores.organisation_id", "opportunity_scores.opportunity_id", "opportunity_scores.id"],
            name="fk_opportunities_current_score",
            use_alter=True,
        ),
        one_of("status", "NEW", "REVIEWED", "QUALIFIED", "DISQUALIFIED", "WATCHING", "ARCHIVED"),
    )
    company_id: Mapped[ID]
    signal_id: Mapped[ID]
    service_id: Mapped[ID]
    status: Mapped[str] = mapped_column(server_default="NEW")
    rationale: Mapped[str]
    assumptions: Mapped[list[Any]] = mapped_column(JSONB, server_default=EMPTY_LIST)
    current_score_id: Mapped[ID | None]
    version: Mapped[int] = mapped_column(server_default="1")


class OpportunityScore(Entity, CreatedAt, Base):
    __tablename__ = "opportunity_scores"
    __table_args__ = owned(
        ref("opportunity_id", "opportunities"),
        ref("scoring_config_id", "scoring_configs"),
        ref("execution_id", "agent_executions"),
        UniqueConstraint("organisation_id", "opportunity_id", "id"),
        Index(None, "opportunity_id", "created_at"),
        between("score", 0, 100),
        between("coverage", 0, 1),
        one_of("tier", "HOT", "WARM", "COLD", "NOT_QUALIFIED", "NEEDS_RESEARCH"),
        CheckConstraint("gate_passed OR tier IN ('NEEDS_RESEARCH', 'NOT_QUALIFIED')", "gate"),
    )
    opportunity_id: Mapped[ID]
    scoring_config_id: Mapped[ID]
    factors: Mapped[Json]
    score: Mapped[Decimal] = mapped_column(Score)
    coverage: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    gate_passed: Mapped[bool]
    tier: Mapped[str]
    explanation: Mapped[str]
    execution_id: Mapped[ID]


class OpportunityCampaign(Tenant, Base):
    __tablename__ = "opportunity_campaigns"
    __table_args__ = (ref("opportunity_id", "opportunities", ondelete="CASCADE"), ref("campaign_id", "campaigns"))
    opportunity_id: Mapped[ID] = mapped_column(primary_key=True)
    campaign_id: Mapped[ID] = mapped_column(primary_key=True)


class OpportunityEvidence(Tenant, Base):
    __tablename__ = "opportunity_evidence"
    __table_args__ = (
        ref("opportunity_id", "opportunities", ondelete="CASCADE"),
        ref("evidence_id", "evidence"),
        one_of("relation", "SUPPORTS", "CONTRADICTS"),
    )
    opportunity_id: Mapped[ID] = mapped_column(primary_key=True)
    evidence_id: Mapped[ID] = mapped_column(primary_key=True)
    relation: Mapped[str] = mapped_column(server_default="SUPPORTS")


# --- Review, monitoring and audit -----------------------------------------------------------------


class OutreachDraft(Entity, Timestamps, Base):
    __tablename__ = "outreach_drafts"
    __table_args__ = owned(
        ref("opportunity_id", "opportunities"),
        UniqueConstraint("opportunity_id", "channel", "revision_no"),
        one_of("channel", "EMAIL_DRAFT", "PROFESSIONAL_MESSAGE_DRAFT"),
        one_of("status", "DRAFT", "PENDING_APPROVAL", "APPROVED", "REJECTED", "EXPIRED"),
        one_of("purpose", "FIRST_MESSAGE", "FOLLOW_UP", "MEETING_REQUEST"),
    )
    opportunity_id: Mapped[ID]
    channel: Mapped[str]
    subject: Mapped[str | None]
    body: Mapped[str]
    revision_no: Mapped[int]
    revision_hash: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="DRAFT")
    purpose: Mapped[str] = mapped_column(server_default="FIRST_MESSAGE")


class DraftEvidence(Tenant, Base):
    __tablename__ = "outreach_draft_evidence"
    __table_args__ = (ref("draft_id", "outreach_drafts", ondelete="CASCADE"), ref("evidence_id", "evidence"))
    draft_id: Mapped[ID] = mapped_column(primary_key=True)
    evidence_id: Mapped[ID] = mapped_column(primary_key=True)


class Conversation(Entity, Timestamps, Base):
    """Where the talk about one opportunity stands. People report every step; OnduAI sends and books nothing."""

    __tablename__ = "conversations"
    __table_args__ = owned(
        ref("opportunity_id", "opportunities"),
        UniqueConstraint("opportunity_id"),
        Index(None, "organisation_id", "stage"),
        one_of("stage", "CONTACTED", "IN_CONVERSATION", "MEETING_BOOKED", "MEETING_HELD", "WON", "LOST"),
        CheckConstraint("stage <> 'MEETING_BOOKED' OR meeting_at IS NOT NULL", "meeting"),
    )
    opportunity_id: Mapped[ID]
    stage: Mapped[str]
    meeting_at: Mapped[When | None]
    next_step: Mapped[str | None]


class ConversationEvent(Entity, CreatedAt, Base):
    __tablename__ = "conversation_events"
    __table_args__ = owned(
        ref("conversation_id", "conversations"),
        ref("user_id", "users"),
        ref("draft_id", "outreach_drafts"),
        UniqueConstraint("draft_id"),  # one exported text is one sent message
        Index(None, "conversation_id"),
        one_of(
            "kind",
            "MESSAGE_SENT",
            "REPLY_RECEIVED",
            "MEETING_BOOKED",
            "MEETING_HELD",
            "MEETING_CANCELLED",
            "WON",
            "LOST",
            "REOPENED",
        ),
    )
    conversation_id: Mapped[ID]
    user_id: Mapped[ID]
    kind: Mapped[str]
    draft_id: Mapped[ID | None]
    meeting_at: Mapped[When | None]
    note: Mapped[str | None]


class Approval(Entity, Timestamps, Base):
    __tablename__ = "approvals"
    __table_args__ = owned(
        ref("requested_by", "users"),
        ref("decided_by", "users"),
        one_of("status", "PENDING", "APPROVED", "REJECTED", "EXPIRED"),
        CheckConstraint(
            "status NOT IN ('APPROVED','REJECTED') OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)", "decision"
        ),
    )
    action_type: Mapped[str]
    target_id: Mapped[ID]
    revision_hash: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="PENDING")
    requested_by: Mapped[ID]
    decided_by: Mapped[ID | None]
    expires_at: Mapped[When]
    decided_at: Mapped[When | None]
    executed_at: Mapped[When | None]
    reason: Mapped[str | None]


class Watchlist(Entity, Timestamps, Base):
    __tablename__ = "watchlists"
    __table_args__ = owned(
        ref("company_id", "companies"), Index(None, "active", "next_run_at"), one_of("cadence", "DAILY", "WEEKLY")
    )
    company_id: Mapped[ID]
    cadence: Mapped[str] = mapped_column(server_default="DAILY")
    timezone: Mapped[str]
    last_success_at: Mapped[When | None]
    active: Mapped[bool] = mapped_column(server_default=text("true"))
    next_run_at: Mapped[When]


class Feedback(Entity, CreatedAt, Base):
    __tablename__ = "feedback"
    __table_args__ = owned(
        ref("opportunity_id", "opportunities"),
        ref("user_id", "users"),
        ForeignKeyConstraint(
            ["organisation_id", "opportunity_id", "score_version_id"],
            ["opportunity_scores.organisation_id", "opportunity_scores.opportunity_id", "opportunity_scores.id"],
            name="fk_feedback_score_version",
        ),
        Index(None, "opportunity_id"),
    )
    opportunity_id: Mapped[ID]
    user_id: Mapped[ID]
    outcome: Mapped[str]
    notes: Mapped[str | None]
    score_version_id: Mapped[ID]


class AuditLog(Entity, CreatedAt, Base):
    __tablename__ = "audit_logs"
    __table_args__ = owned(
        ref("actor_id", "users"),
        ref("execution_id", "agent_executions"),
        Index(None, "organisation_id", "created_at"),
        one_of("decision", "ALLOW", "DENY"),
    )
    actor_id: Mapped[ID | None]
    execution_id: Mapped[ID | None]
    action: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[ID | None]
    decision: Mapped[str]
    trace_id: Mapped[str]
    details: Mapped[Json] = mapped_column("metadata", JSONB, server_default=EMPTY_OBJECT)


class SuppressionEntry(Entity, Timestamps, Base):
    __tablename__ = "suppression_entries"
    __table_args__ = owned(
        ref("company_id", "companies"),
        CheckConstraint("company_id IS NOT NULL OR channel_identifier_hash IS NOT NULL", "target"),
        Index(
            "uq_suppression_active_channel",
            "organisation_id",
            "channel_identifier_hash",
            unique=True,
            postgresql_where=text("active AND channel_identifier_hash IS NOT NULL"),
        ),
    )
    company_id: Mapped[ID | None]
    channel_identifier_hash: Mapped[str | None]
    reason: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class Plugin(Entity, Timestamps, Base):
    __tablename__ = "plugins"
    __table_args__ = owned(
        UniqueConstraint("organisation_id", "name", "version"),
        one_of("kind", "AGENT_PACK", "TOOL", "MODEL", "EMBEDDING"),
        CheckConstraint("NOT enabled OR (tests_passed_at IS NOT NULL AND enabled_by IS NOT NULL)", "enable"),
        ref("enabled_by", "users"),
    )
    name: Mapped[str]
    version: Mapped[str]
    kind: Mapped[str]
    manifest: Mapped[Json]
    tests_passed_at: Mapped[When | None]
    enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    enabled_by: Mapped[ID | None]


class PluginSetting(Entity, Timestamps, Base):
    __tablename__ = "plugin_settings"
    __table_args__ = owned(ref("plugin_id", "plugins", ondelete="CASCADE"), UniqueConstraint("plugin_id", "key"))
    plugin_id: Mapped[ID]
    key: Mapped[str]
    value: Mapped[Json]  # secrets are named here and read from the environment, never stored


class Notification(Entity, CreatedAt, Base):
    """A notice for one person. The event key keeps a repeated event from giving a second notice."""

    __tablename__ = "notifications"
    __table_args__ = owned(
        ref("user_id", "users"),
        UniqueConstraint("organisation_id", "user_id", "event_key"),
        Index(None, "user_id", "created_at"),
        one_of("kind", "RUN_FINISHED", "WATCH_EVENT", "APPROVAL_NEEDED", "APPROVAL_DECIDED"),
        one_of("target_type", "execution", "company", "outreach_draft"),
    )
    user_id: Mapped[ID]
    kind: Mapped[str]
    event_key: Mapped[str]
    message: Mapped[str]
    target_type: Mapped[str]
    target_id: Mapped[ID]
    read_at: Mapped[When | None]


class RetentionSetting(Entity, CreatedAt, Base):
    """Whether old data is deleted. Rows are only added. Without a row nothing is ever deleted."""

    __tablename__ = "retention_settings"
    __table_args__ = owned(
        ref("created_by", "users"), UniqueConstraint("organisation_id", "version_no"), between("days", 30, 3650)
    )
    created_by: Mapped[ID]
    version_no: Mapped[int]
    enabled: Mapped[bool]
    days: Mapped[int]


class RetentionRun(Entity, CreatedAt, Base):
    """Written only by the database function purge_old_data."""

    __tablename__ = "retention_runs"
    __table_args__ = owned(ref("settings_id", "retention_settings"))
    settings_id: Mapped[ID]
    cutoff: Mapped[When]
    counts: Mapped[Json]


PROVIDER_IDS = ("fixture", "ollama", "local-server", "huggingface", "claude", "gemini", "openai")


class ModelSetting(Entity, CreatedAt, Base):
    """What an admin chose. Rows are only added, so a run can always name the model it used."""

    __tablename__ = "model_settings"
    __table_args__ = owned(
        ref("created_by", "users"),
        UniqueConstraint("organisation_id", "version_no"),
        one_of("provider", *PROVIDER_IDS),
    )
    created_by: Mapped[ID]
    version_no: Mapped[int]
    provider: Mapped[str]
    model_id: Mapped[str]
    base_url: Mapped[str] = mapped_column(server_default="")
    context_tokens: Mapped[int]
    input_usd_per_million: Mapped[Decimal] = mapped_column(Cost)
    output_usd_per_million: Mapped[Decimal] = mapped_column(Cost)
    max_run_cost_usd: Mapped[Decimal] = mapped_column(Cost)


class ProviderKey(Entity, CreatedAt, Base):
    __tablename__ = "provider_keys"
    __table_args__ = owned(
        ref("created_by", "users"),
        UniqueConstraint("organisation_id", "provider"),
        one_of("provider", *PROVIDER_IDS),
    )
    created_by: Mapped[ID]
    provider: Mapped[str]
    locked_key: Mapped[bytes]  # see app/vault.py; it is never shown again
