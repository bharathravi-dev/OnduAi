"""Tool contracts (specification section 8): arguments, results and which tools an agent may ever call."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Protocol

from pydantic import Field, StringConstraints

from app.schemas.contracts import ApiModel, Constraints, RunMode

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Domain = Annotated[str, StringConstraints(to_lower=True, pattern=r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$", max_length=253)]
Limit = Annotated[int, Field(ge=1, le=50)]


class WebSearchArgs(ApiModel):
    query: Text
    limit: Limit = 10
    domains: list[Domain] = []


class FetchWebpageArgs(ApiModel):
    url: Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class SearchCompaniesArgs(ApiModel):
    query: Text
    industries: list[Text] = []
    geographies: list[Text] = []
    min_employees: int | None = Field(None, ge=0)
    max_employees: int | None = Field(None, ge=0)
    limit: Limit = 10


class CompanyProfileArgs(ApiModel):
    company_id: uuid.UUID
    domain: Domain


class SearchNewsArgs(ApiModel):
    query: Text
    since: date
    until: date
    limit: Limit = 10


class JobPostingsArgs(ApiModel):
    domain: Domain
    since: date
    limit: Limit = 10


class TendersArgs(ApiModel):
    query: Text
    geography: Text
    limit: Limit = 10


class CrmArgs(ApiModel):
    domain: Domain
    limit: Limit = 10


class KnowledgeArgs(ApiModel):
    query: Text
    capability_version_id: uuid.UUID | None  # null while services are drafted: there is no version yet
    limit: Limit = 8


class CapabilityProfileArgs(ApiModel):
    capability_version_id: uuid.UUID


class DecisionMakersArgs(ApiModel):
    company_id: uuid.UUID
    roles: list[Text]
    limit: Limit = 10


class VerifySourceArgs(ApiModel):
    claim_id: uuid.UUID
    evidence_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)]


class ScoreFactor(ApiModel):
    factor: Literal["SERVICE_MATCH", "SIGNAL_STRENGTH", "ICP_MATCH", "URGENCY", "CONTACT_ACCESS", "EVIDENCE_QUALITY"]
    value: float | None = Field(ge=0, le=100)


class ScoreArgs(ApiModel):
    factors: Annotated[list[ScoreFactor], Field(min_length=6, max_length=6)]
    scoring_config_version_id: uuid.UUID
    company_id: uuid.UUID
    signal_id: uuid.UUID
    service_id: uuid.UUID


class OpportunityArgs(ApiModel):
    opportunity_id: uuid.UUID


class OutreachArgs(OpportunityArgs):
    channel: Literal["EMAIL_DRAFT", "PROFESSIONAL_MESSAGE_DRAFT"]
    recipient_role: Text


class WatchlistArgs(ApiModel):
    watchlist_id: uuid.UUID


class FeedbackArgs(ApiModel):
    campaign_id: uuid.UUID
    limit: Limit = 50


class VersionArgs(ApiModel):
    version_id: uuid.UUID


class ApprovalArgs(ApiModel):
    approval_id: uuid.UUID


class ToolClass(StrEnum):
    READ_EXTERNAL = "READ_EXTERNAL"
    READ_INTERNAL = "READ_INTERNAL"
    READ_RESTRICTED = "READ_RESTRICTED"
    CALCULATION = "CALCULATION"
    DRAFT = "DRAFT"


# Server-only actions (saving leads, approvals, notifications) are deliberately absent: no agent can name them.
TOOLS: Mapping[str, tuple[type[ApiModel], ToolClass]] = {
    "web_search": (WebSearchArgs, ToolClass.READ_EXTERNAL),
    "fetch_webpage": (FetchWebpageArgs, ToolClass.READ_EXTERNAL),
    "search_companies": (SearchCompaniesArgs, ToolClass.READ_EXTERNAL),
    "get_company_profile": (CompanyProfileArgs, ToolClass.READ_EXTERNAL),
    "search_news": (SearchNewsArgs, ToolClass.READ_EXTERNAL),
    "search_job_postings": (JobPostingsArgs, ToolClass.READ_EXTERNAL),
    "search_tenders": (TendersArgs, ToolClass.READ_EXTERNAL),
    "search_knowledge_base": (KnowledgeArgs, ToolClass.READ_INTERNAL),
    "get_capability_profile": (CapabilityProfileArgs, ToolClass.READ_INTERNAL),
    "find_decision_makers": (DecisionMakersArgs, ToolClass.READ_RESTRICTED),
    "verify_source": (VerifySourceArgs, ToolClass.READ_INTERNAL),
    "calculate_opportunity_score": (ScoreArgs, ToolClass.CALCULATION),
    "search_crm": (CrmArgs, ToolClass.READ_RESTRICTED),
    "read_opportunity": (OpportunityArgs, ToolClass.READ_INTERNAL),
    "generate_outreach": (OutreachArgs, ToolClass.DRAFT),
    "read_watchlist": (WatchlistArgs, ToolClass.READ_INTERNAL),
    "read_feedback": (FeedbackArgs, ToolClass.READ_INTERNAL),
    "read_scoring_config": (VersionArgs, ToolClass.READ_INTERNAL),
    "read_policy": (VersionArgs, ToolClass.READ_INTERNAL),
    "read_approval_status": (ApprovalArgs, ToolClass.READ_INTERNAL),
}


@dataclass(frozen=True)
class Source:
    """A page or record an adapter read. The gateway stores it and replaces `key` with an evidence ID."""

    key: str
    uri: str
    title: str
    source_type: str
    excerpt: str
    content_hash: str
    publisher: str | None = None
    document_id: uuid.UUID | None = None
    published_at: datetime | None = None


@dataclass(frozen=True)
class AdapterResult:
    """`data` items name their source as {"source": key}; the gateway turns that into {"evidenceId": id}."""

    data: Any
    sources: list[Source] = field(default_factory=list)
    evidence_ids: list[uuid.UUID] = field(default_factory=list)  # records that already exist


@dataclass(frozen=True)
class TaskContext:
    """Issued by the orchestrator from stored records. Nothing here comes from a model."""

    organisation_id: uuid.UUID
    user_id: uuid.UUID
    execution_id: uuid.UUID
    task_id: uuid.UUID
    agent_code: str
    mode: RunMode
    constraints: Constraints
    trace_id: str


class Adapter(Protocol):
    name: str
    modes: frozenset[RunMode]
    tools: frozenset[str]
    allowed_domains: frozenset[str]
    reads_elsewhere: bool  # another company's servers fetch the page, not this machine

    def run(self, ctx: TaskContext, tool: str, args: Any) -> AdapterResult: ...


class ToolError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


class ToolErrorBody(ApiModel):
    code: str
    message: str
    retryable: bool


class ToolResult(ApiModel):
    ok: bool
    data: Any | None
    evidence_ids: list[uuid.UUID]
    error: ToolErrorBody | None
