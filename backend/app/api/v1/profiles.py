"""What a campaign needs before it can run: customer profiles, services and scoring settings."""

import uuid
from typing import Annotated, Any

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import AwareDatetime, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.paging import PageQuery, idempotency_key, page
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel
from app.schemas.generated.ag004 import Profile
from app.services.audit import record
from app.services.campaigns import KEYS
from app.services.model_settings import effective
from app.services.rescoring import approve_config, new_config

api = APIBlueprint("profiles", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Campaign settings")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]


class NewProfile(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    profile: Profile

    @model_validator(mode="after")
    def _sizes(self) -> "NewProfile":
        low, high = self.profile.min_employees, self.profile.max_employees
        if low is not None and high is not None and low.root > high.root:
            raise ValueError("The smallest size is above the largest size")
        return self


class ProfileOut(ApiModel):
    id: uuid.UUID
    name: str
    version: int
    status: str
    profile: Profile
    created_at: AwareDatetime


class ProfilePage(ApiModel):
    items: list[ProfileOut]
    next_cursor: str | None
    total: int


class ProfilePath(ApiModel):
    profile_id: uuid.UUID


class ProfileDecision(ApiModel):
    version: Annotated[int, Field(ge=1)]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class VersionPath(ApiModel):
    version_id: uuid.UUID


class ServiceSource(ApiModel):
    title: str
    excerpt: str


class ServiceOut(ApiModel):
    id: uuid.UUID
    name: str
    description: str
    industries: list[str]
    technologies: list[str]
    problems: list[str]
    sources: list[ServiceSource]


class ServiceVersion(ApiModel):
    id: uuid.UUID
    version: int
    status: str
    services: list[ServiceOut]


class ServiceVersions(ApiModel):
    items: list[ServiceVersion]


class ScoringOut(ApiModel):
    id: uuid.UUID
    version: int
    status: str
    weights: dict[str, int]


Weight = Annotated[int, Field(ge=0, le=100, strict=True)]


class Weights(ApiModel):
    """The factor names are fixed codes, so they are not turned into camelCase."""

    model_config = ConfigDict(alias_generator=None)
    SERVICE_MATCH: Weight
    SIGNAL_STRENGTH: Weight
    ICP_MATCH: Weight
    URGENCY: Weight
    CONTACT_ACCESS: Weight
    EVIDENCE_QUALITY: Weight

    @model_validator(mode="after")
    def _total(self) -> "Weights":
        if sum(self.model_dump().values()) != 100:
            raise ValueError("The weights must total 100")
        return self


class NewScoring(ApiModel):
    weights: Weights


class ScoringVersions(ApiModel):
    items: list[ScoringOut]


class SettingsOut(ApiModel):
    data_mode: str
    model_provider: str
    model_id: str
    embedding_model: str
    external_outreach_enabled: bool
    max_companies: int
    max_run_tool_calls: int
    max_run_seconds: int
    max_run_tokens: int
    max_run_cost_usd: float


def _out(row: t.CustomerProfile) -> ProfileOut:
    return ProfileOut(
        id=row.id,
        name=row.name,
        version=row.version_no,
        status=row.status,
        profile=Profile.model_validate(row.profile),
        created_at=row.created_at,
    )


@api.get("/customer-profiles", summary="List customer profiles", responses={200: ProfilePage}, security=BEARER)
@require()
def profiles(query: PageQuery):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        table = t.CustomerProfile
        rows, cursor, total = page(session, query, select(table), table.created_at, table.id)
        items = [_out(r[0]) for r in rows]
    return ProfilePage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


@api.post("/customer-profiles", summary="Draft a customer profile", responses={201: ProfileOut}, security=BEARER)
@require(Role.ADMIN, Role.SALES)
def create_profile(body: NewProfile):
    """The ID comes from the idempotency key. The same name again makes the next version."""
    organisation_id = g.actor.organisation_id
    profile_id = uuid.uuid5(KEYS, f"{organisation_id}:profile:{idempotency_key()}")
    values: dict[str, Any] = body.profile.model_dump(mode="json", by_alias=True)
    with tenant_session(current_app.extensions["onduai"].engine, organisation_id) as session:
        existing = session.get(t.CustomerProfile, profile_id)
        if existing is None:
            last = session.scalar(
                select(func.max(t.CustomerProfile.version_no)).where(t.CustomerProfile.name == body.name)
            )
            made = session.execute(
                insert(t.CustomerProfile)
                .values(
                    id=profile_id,
                    organisation_id=organisation_id,
                    name=body.name,
                    version_no=(last or 0) + 1,
                    profile=values,
                    status="DRAFT",
                )
                .on_conflict_do_nothing()
                .returning(t.CustomerProfile.id)
            ).first()
            if made is None:
                raise ApiError(409, "Another profile with this name was saved at the same time. Try again")
            existing = session.get_one(t.CustomerProfile, profile_id)
        if (existing.name, existing.profile) != (body.name, values):
            raise ApiError(409, "This Idempotency-Key was used for a different request")
        return _out(existing).model_dump(mode="json", by_alias=True), 201


@api.post(
    "/customer-profiles/<uuid:profile_id>/approve",
    summary="Approve a customer profile",
    responses={200: ProfileOut},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def approve_profile(path: ProfilePath, body: ProfileDecision):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = session.scalars(
            select(t.CustomerProfile).where(t.CustomerProfile.id == path.profile_id).with_for_update()
        ).first()
        if row is None:
            raise ApiError(404, "The profile was not found")
        if row.version_no != body.version or row.status == "SUPERSEDED":
            raise ApiError(409, "The profile has changed. Read it again first", code="STALE_VERSION")
        if row.status == "DRAFT":
            row.status, row.approved_by, row.approved_at = "APPROVED", g.actor.user_id, func.now()
            record(session, g.actor, "APPROVE_PROFILE", "customer_profile", row.id, {"reason": body.reason})
            session.flush()
        return _out(row).model_dump(mode="json", by_alias=True)


def _services(session: Session) -> dict[uuid.UUID, list[ServiceOut]]:
    """The services of each list, with the permitted text they were taken from."""
    sources: dict[uuid.UUID, list[ServiceSource]] = {}
    for service_id, title, excerpt in session.execute(
        select(t.CapabilityEvidence.capability_id, t.Evidence.title, t.Evidence.excerpt)
        .join(t.Evidence, t.Evidence.id == t.CapabilityEvidence.evidence_id)
        .where(t.Evidence.permission_status == "ALLOWED")
        .order_by(t.Evidence.id)
    ):
        sources.setdefault(service_id, []).append(ServiceSource(title=title, excerpt=excerpt))
    found: dict[uuid.UUID, list[ServiceOut]] = {}
    for s in session.scalars(select(t.Capability).order_by(t.Capability.name)):
        found.setdefault(s.capability_version_id, []).append(
            ServiceOut(
                id=s.id,
                name=s.name,
                description=s.description,
                industries=s.industries,
                technologies=s.technologies,
                problems=s.problems,
                sources=sources.get(s.id, []),
            )
        )
    return found


@api.get("/capability-versions", summary="Service lists", responses={200: ServiceVersions}, security=BEARER)
@require()
def service_versions():
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        services = _services(session)
        rows = session.scalars(select(t.CapabilityVersion).order_by(t.CapabilityVersion.version_no.desc()))
        items = [
            ServiceVersion(id=v.id, version=v.version_no, status=v.status, services=services.get(v.id, []))
            for v in rows
        ]
    return ServiceVersions(items=items).model_dump(mode="json", by_alias=True)


@api.post(
    "/capability-versions/<uuid:version_id>/approve",
    summary="Approve a service list",
    responses={200: ServiceVersion},
    security=BEARER,
)
@require(Role.ADMIN)
def approve_services(path: VersionPath, body: ProfileDecision):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = session.scalars(
            select(t.CapabilityVersion).where(t.CapabilityVersion.id == path.version_id).with_for_update()
        ).first()
        if row is None:
            raise ApiError(404, "The service list was not found")
        if row.version_no != body.version or row.status == "SUPERSEDED":
            raise ApiError(409, "The service list has changed. Read it again first", code="STALE_VERSION")
        services = _services(session).get(row.id, [])
        if not services:
            raise ApiError(409, "The service list is empty")
        if row.status == "DRAFT":
            row.status, row.approved_by, row.approved_at = "APPROVED", g.actor.user_id, func.now()
            record(session, g.actor, "APPROVE_SERVICES", "capability_version", row.id, {"reason": body.reason})
            session.flush()
        return ServiceVersion(id=row.id, version=row.version_no, status=row.status, services=services).model_dump(
            mode="json", by_alias=True
        )


def _scoring(row: t.ScoringConfig) -> ScoringOut:
    return ScoringOut(id=row.id, version=row.version_no, status=row.status, weights=row.weights)


@api.get("/scoring-configs", summary="Scoring settings", responses={200: ScoringVersions}, security=BEARER)
@require()
def scoring_configs():
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        rows = session.scalars(select(t.ScoringConfig).order_by(t.ScoringConfig.version_no.desc()))
        items = [_scoring(r) for r in rows]
    return ScoringVersions(items=items).model_dump(mode="json", by_alias=True)


@api.post("/scoring-configs", summary="Draft other weights", responses={201: ScoringOut}, security=BEARER)
@require(Role.ADMIN)
def draft_scoring(body: NewScoring):
    organisation_id = g.actor.organisation_id
    config_id = uuid.uuid5(KEYS, f"{organisation_id}:scoring:{idempotency_key()}")
    with tenant_session(current_app.extensions["onduai"].engine, organisation_id) as session:
        row = new_config(session, g.actor, config_id, body.weights.model_dump())
        return _scoring(row).model_dump(mode="json", by_alias=True), 201


@api.post(
    "/scoring-configs/<uuid:version_id>/approve",
    summary="Approve scoring settings",
    responses={200: ScoringOut},
    security=BEARER,
)
@require(Role.ADMIN)
def approve_scoring(path: VersionPath, body: ProfileDecision):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        row = approve_config(session, g.actor, path.version_id, body.version, body.reason)
        return _scoring(row).model_dump(mode="json", by_alias=True)


@api.get("/settings", summary="Server settings, without keys", responses={200: SettingsOut}, security=BEARER)
@require(Role.ADMIN)
def server_settings():
    services = current_app.extensions["onduai"]
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        settings = effective(session, services.settings)
    settings = settings.model_copy(
        update={"max_run_seconds": settings.run_seconds, "max_run_tokens": settings.run_tokens}
    )
    values = {name: getattr(settings, name) for name in SettingsOut.model_fields}
    return SettingsOut(**values).model_dump(mode="json", by_alias=True)
