"""Step 1, Find: search the internet for a business domain, then check the chosen companies."""

import uuid
from typing import Annotated, Any

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.paging import idempotency_key
from app.api.v1.assist import accepted
from app.api.v1.campaigns import RunAccepted
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import AgentMode, ApiModel, RunMode
from app.services.assist import request_assist
from app.services.campaigns import create_campaign, request_run

api = APIBlueprint("find", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Find")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
Name = Annotated[str, Field(min_length=2, max_length=120)]


class NewSearch(ApiModel):
    business_domain: Name
    place: Annotated[str, Field(max_length=120)] | None = None
    need: Annotated[str, Field(max_length=200)] | None = None
    limit: Annotated[int, Field(ge=1, le=20)] = 10


class SearchPath(ApiModel):
    search_id: uuid.UUID


class FoundPage(ApiModel):
    title: str
    url: str
    kind: str
    text: str
    published_at: AwareDatetime | None
    evidence_id: uuid.UUID


class FoundCompany(FoundPage):
    name: str
    domain: str
    industry: str | None
    place: str | None
    pages: list[FoundPage]
    company_id: uuid.UUID | None  # when an earlier run has already checked it
    may_contact: bool


class SearchLine(ApiModel):
    text: str
    why: str
    results: int
    error: str | None


class SearchOut(ApiModel):
    id: uuid.UUID
    status: str
    mode: RunMode
    business_domain: str
    place: str | None
    need: str | None
    created_at: AwareDatetime
    problem: str | None
    searches: list[SearchLine]
    companies: list[FoundCompany]
    others: list[FoundPage]


class SearchItem(ApiModel):
    id: uuid.UUID
    status: str
    business_domain: str
    place: str | None
    companies: int
    created_at: AwareDatetime


class SearchList(ApiModel):
    items: list[SearchItem]


class CheckRequest(ApiModel):
    domains: Annotated[list[str], Field(min_length=1, max_length=20)]
    icp_id: uuid.UUID
    capability_version_id: uuid.UUID
    agent_mode: AgentMode = AgentMode.NATIVE


def _session() -> Any:
    return tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id)


def _runs() -> Any:
    return (
        select(t.AgentExecution, t.AgentTask)
        .join(t.AgentTask, t.AgentTask.execution_id == t.AgentExecution.id)
        .where(t.AgentExecution.snapshot["kind"].astext == "FIND", t.AgentTask.agent_code == "AG-004")
    )


def _one(session: Session, search_id: uuid.UUID) -> tuple[t.AgentExecution, t.AgentTask]:
    row = session.execute(_runs().where(t.AgentExecution.id == search_id)).first()
    if row is None:
        raise ApiError(404, "The search was not found")
    return row[0], row[1]


@api.post(
    "/lead-searches",
    summary="Search the internet for companies in a business domain",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def start_search(body: NewSearch):
    request = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(by_alias=True).items()}
    request |= {k: request[k] or None for k in ("place", "need")}
    settings = current_app.extensions["onduai"].settings
    with _session() as session:
        return accepted(request_assist(session, g.actor, settings, idempotency_key(), "FIND", request))


@api.get("/lead-searches", summary="The newest searches", responses={200: SearchList}, security=BEARER)
@require()
def list_searches():
    with _session() as session:
        rows = session.execute(_runs().order_by(t.AgentExecution.created_at.desc()).limit(10)).all()
        items = [
            SearchItem(
                id=run.id,
                status=run.status,
                business_domain=run.snapshot["input"]["businessDomain"],
                place=run.snapshot["input"]["place"],
                companies=len((task.output or {}).get("companies", [])),
                created_at=run.created_at,
            )
            for run, task in rows
        ]
    return SearchList(items=items).model_dump(mode="json", by_alias=True)


@api.get(
    "/lead-searches/<uuid:search_id>",
    summary="One search with its results",
    responses={200: SearchOut},
    security=BEARER,
)
@require()
def read_search(path: SearchPath):
    with _session() as session:
        run, task = _one(session, path.search_id)
        out, asked = task.output or {}, run.snapshot["input"]
        # A page that was withdrawn after the search is not shown again.
        ids = [uuid.UUID(p["evidenceId"]) for c in out.get("companies", []) for p in [c, *c["pages"]]]
        ids += [uuid.UUID(p["evidenceId"]) for p in out.get("others", [])]
        usable = {
            str(i)
            for i in session.scalars(
                select(t.Evidence.id).where(t.Evidence.id.in_(ids), t.Evidence.permission_status == "ALLOWED")
            )
        }
        known = {
            domain: company_id
            for domain, company_id in session.execute(
                select(t.Company.canonical_domain, t.Company.id).where(
                    t.Company.canonical_domain.in_([c["domain"] for c in out.get("companies", [])])
                )
            )
        }
        blocked = set(
            session.scalars(
                select(t.SuppressionEntry.company_id).where(
                    t.SuppressionEntry.active, t.SuppressionEntry.company_id.in_(list(known.values()))
                )
            )
        )
        errors = (task.error or {}).get("errors", [])
        reply = SearchOut(
            id=run.id,
            status=run.status,
            mode=RunMode(run.mode),
            business_domain=asked["businessDomain"],
            place=asked["place"],
            need=asked["need"],
            created_at=run.created_at,
            problem=errors[0]["message"] if errors else None,
            searches=[SearchLine.model_validate(s) for s in out.get("searches", [])],
            companies=[
                FoundCompany.model_validate(
                    c
                    | {
                        "pages": [p for p in c["pages"] if p["evidenceId"] in usable],
                        "companyId": known.get(c["domain"]),
                        "mayContact": known.get(c["domain"]) not in blocked,
                    }
                )
                for c in out.get("companies", [])
                if c["evidenceId"] in usable
            ],
            others=[FoundPage.model_validate(p) for p in out.get("others", []) if p["evidenceId"] in usable],
        )
    return reply.model_dump(mode="json", by_alias=True)


@api.post(
    "/lead-searches/<uuid:search_id>/check",
    summary="Let the agents check the chosen companies",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def check_companies(path: SearchPath, body: CheckRequest):
    """Makes a campaign for this search and runs it for these companies only."""
    settings, key = current_app.extensions["onduai"].settings, idempotency_key()
    with _session() as session:
        run, task = _one(session, path.search_id)
        if run.mode.lower() != settings.data_mode:
            raise ApiError(409, "This search was made in another data mode")
        found = {c["domain"]: c for c in (task.output or {}).get("companies", [])}
        chosen = list(dict.fromkeys(body.domains))
        if any(d not in found for d in chosen):
            raise ApiError(422, "Choose companies from this search only")
        if len(chosen) > settings.max_companies:
            raise ApiError(422, f"Choose at most {settings.max_companies} companies")
        scoring = session.scalars(
            select(t.ScoringConfig.id)
            .where(t.ScoringConfig.status == "APPROVED")
            .order_by(t.ScoringConfig.version_no.desc())
            .limit(1)
        ).first()
        if scoring is None:
            raise ApiError(409, "Approved scoring settings are needed first")
        asked = run.snapshot["input"]
        title = f"{asked['businessDomain']}{' in ' + asked['place'] if asked['place'] else ''}"
        need = f" that may need {asked['need']}" if asked["need"] else ""
        campaign = create_campaign(
            session,
            g.actor,
            f"find:{key}",
            {
                "name": title[:200],
                "objective": f"Check companies in {title}{need}",
                "icp_id": body.icp_id,
                "capability_version_id": body.capability_version_id,
                "scoring_config_id": scoring,
                "limits": {"maxCompanies": len(chosen)},
            },
        )
        fields = ("name", "domain", "industry", "place", "url", "evidenceId")
        request = {
            "mode": run.mode,
            "maxCompanies": len(chosen),
            "agentMode": body.agent_mode.value,
            "enabledOptionalAgents": [],
            "picked": [{f: found[d][f] for f in fields} for d in chosen],
        }
        return accepted(request_run(session, g.actor, settings, f"find:{key}", campaign.id, request))
