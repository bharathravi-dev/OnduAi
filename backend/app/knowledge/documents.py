"""Upload, approve and withdraw documents. The API does this; the worker does the slower embedding."""

import hashlib
import os
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.auth.access import Actor
from app.config import Settings
from app.knowledge.parse import UnreadableFile, read_file, split
from app.models import tables as t


def upload(
    session: Session, actor: Actor, settings: Settings, name: str, content: bytes, title: str, source: str
) -> t.KnowledgeDocument:
    """The same file uploaded again is the same document."""
    digest = hashlib.sha256(content).hexdigest()
    found = session.scalars(select(t.KnowledgeDocument).where(t.KnowledgeDocument.content_hash == digest)).first()
    if found is not None:
        return found
    try:
        chunks = split(read_file(name, content))
    except UnreadableFile as exc:
        raise ApiError(422, str(exc)) from exc
    key = f"{actor.organisation_id}/{digest}"  # built by us, so an uploaded name can never choose a path
    _store_file(Path(settings.file_dir) / key, content)
    document = t.KnowledgeDocument(
        organisation_id=actor.organisation_id,
        title=title,
        source_uri=source,
        storage_key=key,
        content_hash=digest,
        permission_status="ALLOWED",
        status="DRAFT",
    )
    session.add(document)
    session.flush()
    session.add_all(
        t.KnowledgeChunk(
            organisation_id=actor.organisation_id,
            document_id=document.id,
            chunk_no=number,
            excerpt=chunk.text,
            content_hash=hashlib.sha256(chunk.text.encode()).hexdigest(),
            heading_path=chunk.headings,
            token_count=chunk.tokens,
        )
        for number, chunk in enumerate(chunks, 1)
    )
    _audit(session, actor, "UPLOAD_DOCUMENT", document, None)
    return document


def approve(session: Session, actor: Actor, document_id: uuid.UUID, version: int, reason: str) -> t.KnowledgeDocument:
    document = _locked(session, document_id, version)
    if document.status == "REVOKED":
        raise ApiError(409, "A withdrawn document cannot be approved")
    if document.status == "DRAFT":
        document.status, document.version = "APPROVED", document.version + 1
        _queue(session, document, "UPSERT")
        _audit(session, actor, "APPROVE_DOCUMENT", document, reason)
    return document


def withdraw(session: Session, actor: Actor, document_id: uuid.UUID, version: int, reason: str) -> t.KnowledgeDocument:
    """Search stops using it at once, because search checks the record here. The index is cleaned after."""
    document = _locked(session, document_id, version)
    if document.status != "REVOKED":
        document.status, document.permission_status = "REVOKED", "REVOKED"
        document.version += 1
        session.execute(
            update(t.Evidence).where(t.Evidence.document_id == document.id).values(permission_status="REVOKED")
        )
        _queue(session, document, "DELETE")
        _audit(session, actor, "WITHDRAW_DOCUMENT", document, reason)
    return document


def _locked(session: Session, document_id: uuid.UUID, version: int) -> t.KnowledgeDocument:
    document = session.scalars(
        select(t.KnowledgeDocument).where(t.KnowledgeDocument.id == document_id).with_for_update()
    ).first()
    if document is None:
        raise ApiError(404, "The document was not found")
    if document.version != version:
        raise ApiError(409, "The document has changed. Read it again first", code="STALE_VERSION")
    return document


def _queue(session: Session, document: t.KnowledgeDocument, operation: str) -> None:
    session.add(t.IndexOutbox(organisation_id=document.organisation_id, document_id=document.id, operation=operation))


def _audit(session: Session, actor: Actor, action: str, document: t.KnowledgeDocument, reason: str | None) -> None:
    session.add(
        t.AuditLog(
            organisation_id=actor.organisation_id,
            actor_id=actor.user_id,
            action=action,
            entity_type="knowledge_document",
            entity_id=document.id,
            decision="ALLOW",
            trace_id=uuid.uuid4().hex,
            details={"reason": reason, "at": datetime.now(UTC).isoformat()},
        )
    )


def _store_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content)
    os.replace(file.name, path)
