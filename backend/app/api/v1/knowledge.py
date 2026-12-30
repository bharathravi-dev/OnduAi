"""Company documents: upload, approve, withdraw."""

import uuid
from typing import Annotated

from flask import current_app, g
from flask_openapi3 import APIBlueprint, FileStorage, Tag
from pydantic import AwareDatetime, Field
from sqlalchemy import func, select

from app.api.errors import ApiError
from app.api.paging import PageQuery, page
from app.auth.access import Role, require
from app.db import tenant_session
from app.knowledge import documents
from app.models import tables as t
from app.schemas.contracts import ApiModel

api = APIBlueprint("knowledge", __name__, url_prefix="/api/v1/knowledge", abp_tags=[Tag(name="Knowledge")])
BEARER: list[dict[str, list[str]]] = [{"bearer": []}]


class UploadForm(ApiModel):
    file: FileStorage
    title: Annotated[str, Field(min_length=1, max_length=300)]
    source: Annotated[str, Field(max_length=500)] = "upload"


class DocumentPath(ApiModel):
    document_id: uuid.UUID


class Decision(ApiModel):
    version: Annotated[int, Field(ge=1)]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class DocumentOut(ApiModel):
    id: uuid.UUID
    title: str
    source: str
    status: str
    version: int
    chunks: int
    searchable_chunks: int
    created_at: AwareDatetime


class DocumentPage(ApiModel):
    items: list[DocumentOut]
    next_cursor: str | None
    total: int


class ChunkOut(ApiModel):
    number: int
    headings: list[str]
    text: str
    index_status: str


class DocumentDetail(DocumentOut):
    decision_reason: str | None
    preview: list[ChunkOut]


PREVIEW_CHUNKS = 50


def _out(session, document: t.KnowledgeDocument) -> DocumentOut:
    total, ready = session.execute(
        select(func.count(), func.count().filter(t.KnowledgeChunk.index_status == "INDEXED")).where(
            t.KnowledgeChunk.document_id == document.id
        )
    ).one()
    return DocumentOut(
        id=document.id,
        title=document.title,
        source=document.source_uri,
        status=document.status,
        version=document.version,
        chunks=total,
        searchable_chunks=ready if document.status == "APPROVED" else 0,
        created_at=document.created_at,
    )


@api.post("/documents", summary="Upload a document", responses={202: DocumentOut}, security=BEARER)
@require(Role.ADMIN)
def upload(form: UploadForm):
    services = current_app.extensions["onduai"]
    content = form.file.read()
    if not content:
        raise ApiError(422, "The file is empty")
    with tenant_session(services.engine, g.actor.organisation_id) as session:
        document = documents.upload(
            session, g.actor, services.settings, form.file.filename or "", content, form.title, form.source
        )
        return _out(session, document).model_dump(mode="json", by_alias=True), 202


@api.get("/documents", summary="List documents", responses={200: DocumentPage}, security=BEARER)
@require()
def listed(query: PageQuery):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        table = t.KnowledgeDocument
        rows, cursor, total = page(session, query, select(table), table.created_at, table.id)
        items = [_out(session, r[0]) for r in rows]
    return DocumentPage(items=items, next_cursor=cursor, total=total).model_dump(mode="json", by_alias=True)


@api.get(
    "/documents/<uuid:document_id>",
    summary="A document with its text",
    responses={200: DocumentDetail},
    security=BEARER,
)
@require(Role.ADMIN)
def detail(path: DocumentPath):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        document = session.get(t.KnowledgeDocument, path.document_id)
        if document is None:
            raise ApiError(404, "The document was not found")
        chunks = session.scalars(
            select(t.KnowledgeChunk)
            .where(t.KnowledgeChunk.document_id == document.id)
            .order_by(t.KnowledgeChunk.chunk_no)
            .limit(PREVIEW_CHUNKS)
        )
        preview = [
            ChunkOut(number=c.chunk_no, headings=c.heading_path, text=c.excerpt, index_status=c.index_status)
            for c in chunks
        ]
        decided = session.scalars(
            select(t.AuditLog.details)
            .where(
                t.AuditLog.entity_id == document.id,
                t.AuditLog.action.in_(("APPROVE_DOCUMENT", "WITHDRAW_DOCUMENT")),
            )
            .order_by(t.AuditLog.created_at.desc())
            .limit(1)
        ).first()
        reason = decided["reason"] if decided else None
        shown = DocumentDetail(**_out(session, document).model_dump(), decision_reason=reason, preview=preview)
    return shown.model_dump(mode="json", by_alias=True)


@api.post(
    "/documents/<uuid:document_id>/approve",
    summary="Approve a document for search",
    responses={200: DocumentOut},
    security=BEARER,
)
@require(Role.ADMIN)
def approve(path: DocumentPath, body: Decision):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        document = documents.approve(session, g.actor, path.document_id, body.version, body.reason)
        session.flush()
        return _out(session, document).model_dump(mode="json", by_alias=True)


@api.post(
    "/documents/<uuid:document_id>/withdraw",
    summary="Stop using a document",
    responses={200: DocumentOut},
    security=BEARER,
)
@require(Role.ADMIN)
def withdraw(path: DocumentPath, body: Decision):
    with tenant_session(current_app.extensions["onduai"].engine, g.actor.organisation_id) as session:
        document = documents.withdraw(session, g.actor, path.document_id, body.version, body.reason)
        session.flush()
        return _out(session, document).model_dump(mode="json", by_alias=True)
