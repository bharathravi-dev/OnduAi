"""Ask one agent for a draft: services from documents, a customer profile, or a look at the feedback."""

import uuid
from typing import Annotated, Any

from flask import current_app, g
from flask_openapi3 import APIBlueprint, Tag
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.paging import idempotency_key
from app.api.v1.campaigns import CampaignPath, RunAccepted
from app.auth.access import Role, require
from app.db import tenant_session
from app.models import tables as t
from app.schemas.contracts import ApiModel
from app.services.assist import request_assist
from app.services.audit import record

api = APIBlueprint("assist", __name__, url_prefix="/api/v1", abp_tags=[Tag(name="Drafts by an agent")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]
Words = Annotated[str, Field(min_length=1, max_length=200)]
MIN_FEEDBACK = 20
MAX_FEEDBACK = 50  # what the feedback tool returns in one call


class DraftServices(ApiModel):
    document_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=20)]


class DraftProfile(ApiModel):
    name: Words
    objective: Annotated[str, Field(min_length=10, max_length=2000)]
    capability_version_id: uuid.UUID
    geographies: Annotated[list[Words], Field(max_length=20)] = []
    exclusions: Annotated[list[Words], Field(max_length=20)] = []


class ServicePath(ApiModel):
    version_id: uuid.UUID
    service_id: uuid.UUID


class ServiceChange(ApiModel):
    name: Words
    description: Annotated[str, Field(min_length=1, max_length=2000)]
    industries: Annotated[list[Words], Field(max_length=30)]
    technologies: Annotated[list[Words], Field(max_length=30)]
    problems: Annotated[list[Words], Field(max_length=30)]


def accepted(run: t.AgentExecution) -> tuple[dict[str, Any], int]:
    url = f"/api/v1/executions/{run.id}"
    reply = RunAccepted(execution_id=run.id, status=run.status, status_url=url, stream_url=f"{url}/stream")
    return reply.model_dump(mode="json", by_alias=True), 202


def _session() -> Any:
    return tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id)


@api.post(
    "/capability-versions/draft",
    summary="Draft our services from approved documents",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN)
def draft_services(body: DraftServices):
    wanted = sorted(set(body.document_ids))
    with _session() as session:
        ready = session.scalars(
            select(t.KnowledgeDocument.id).where(
                t.KnowledgeDocument.id.in_(wanted),
                t.KnowledgeDocument.status == "APPROVED",
                t.KnowledgeDocument.permission_status == "ALLOWED",
            )
        ).all()
        if len(ready) != len(wanted):
            raise ApiError(409, "Choose approved documents only")
        waiting = session.scalar(
            select(func.count()).where(
                t.KnowledgeChunk.document_id.in_(wanted), t.KnowledgeChunk.index_status != "INDEXED"
            )
        )
        if waiting:
            raise ApiError(409, "A document is still being prepared for search. Try again in a moment")
        request = {
            "organisationId": str(g.actor.organisation_id),
            "mode": "INGEST",
            "documentIds": [str(i) for i in wanted],
            "query": "services we offer, the industries and technologies, and the problems they solve",
            "capabilityVersionId": None,
        }
        settings = current_app.extensions["onduai"].settings
        return accepted(request_assist(session, g.actor, settings, idempotency_key(), "DRAFT_SERVICES", request))


def _draft_service(session: Session, path: ServicePath) -> t.Capability:
    version = session.scalars(
        select(t.CapabilityVersion).where(t.CapabilityVersion.id == path.version_id).with_for_update()
    ).first()
    service = session.get(t.Capability, path.service_id)
    if version is None or service is None or service.capability_version_id != version.id:
        raise ApiError(404, "The service was not found")
    if version.status != "DRAFT":
        raise ApiError(409, "An approved service list cannot be changed")
    return service


@api.patch(
    "/capability-versions/<uuid:version_id>/services/<uuid:service_id>",
    summary="Correct a drafted service",
    security=BEARER,
)
@require(Role.ADMIN)
def change_service(path: ServicePath, body: ServiceChange):
    with _session() as session:
        service = _draft_service(session, path)
        taken = session.scalars(
            select(t.Capability.id).where(
                t.Capability.capability_version_id == path.version_id,
                func.lower(t.Capability.name) == body.name.lower(),
                t.Capability.id != service.id,
            )
        ).first()
        if taken:
            raise ApiError(409, "Another service in this list has that name")
        for field, value in body.model_dump().items():
            setattr(service, field, value)
        record(session, g.actor, "CHANGE_DRAFT_SERVICE", "capability", service.id, {"name": body.name})
    return "", 204


@api.delete(
    "/capability-versions/<uuid:version_id>/services/<uuid:service_id>",
    summary="Leave a service out of the draft",
    security=BEARER,
)
@require(Role.ADMIN)
def remove_service(path: ServicePath):
    with _session() as session:
        service = _draft_service(session, path)
        record(session, g.actor, "REMOVE_DRAFT_SERVICE", "capability", service.id, {"name": service.name})
        session.delete(service)
    return "", 204


@api.post(
    "/customer-profiles/draft",
    summary="Draft a customer profile from a goal",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def draft_profile(body: DraftProfile):
    with _session() as session:
        version = session.get(t.CapabilityVersion, body.capability_version_id)
        if version is None or version.status != "APPROVED":
            raise ApiError(409, "Choose an approved service list")
        request = {
            "objective": body.objective,
            "capabilityVersionId": str(body.capability_version_id),
            "preferredGeographies": body.geographies,
            "constraints": body.exclusions,
        }
        settings = current_app.extensions["onduai"].settings
        run = request_assist(session, g.actor, settings, idempotency_key(), "DRAFT_PROFILE", request, name=body.name)
        return accepted(run)


@api.post(
    "/campaigns/<uuid:campaign_id>/learn",
    summary="Look for patterns in the feedback",
    responses={202: RunAccepted},
    security=BEARER,
)
@require(Role.ADMIN, Role.SALES)
def learn(path: CampaignPath):
    """The answer is advice. No profile, prompt or score weight changes."""
    with _session() as session:
        campaign = session.get(t.Campaign, path.campaign_id)
        if campaign is None:
            raise ApiError(404, "The campaign was not found")
        ids = session.scalars(
            select(t.Feedback.id)
            .join(t.OpportunityCampaign, t.OpportunityCampaign.opportunity_id == t.Feedback.opportunity_id)
            .where(t.OpportunityCampaign.campaign_id == campaign.id)
            .order_by(t.Feedback.created_at.desc(), t.Feedback.id)
            .limit(MAX_FEEDBACK)
        ).all()
        request = {
            "campaignId": str(campaign.id),
            "feedbackIds": [str(i) for i in ids],
            "scoringConfigVersionId": str(campaign.scoring_config_id),
            "minSampleSize": MIN_FEEDBACK,
        }
        settings = current_app.extensions["onduai"].settings
        return accepted(request_assist(session, g.actor, settings, idempotency_key(), "LEARN", request))
