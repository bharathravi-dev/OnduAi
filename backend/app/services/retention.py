"""Deleting old data after a set time. It is off until an admin turns it on. What is deleted is decided in one place:
the database function `purge_old_data` (migration 0008), which also checks the admin's choice itself."""

import logging
import uuid
from pathlib import Path

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.auth.access import Actor
from app.config import Settings
from app.db import queue_session, tenant_session
from app.models import tables as t
from app.services.audit import record
from app.services.locks import lock

log = logging.getLogger("onduai.retention")
DEFAULT_DAYS = 90


def latest(session: Session) -> t.RetentionSetting | None:
    table = t.RetentionSetting
    return session.scalars(select(table).order_by(table.version_no.desc()).limit(1)).first()


def last_run(session: Session) -> t.RetentionRun | None:
    return session.scalars(select(t.RetentionRun).order_by(t.RetentionRun.created_at.desc()).limit(1)).first()


def choose(session: Session, actor: Actor, enabled: bool, days: int, reason: str) -> None:
    lock(session, actor.organisation_id, "retention-settings")
    before = latest(session)
    row = t.RetentionSetting(
        organisation_id=actor.organisation_id,
        created_by=actor.user_id,
        version_no=before.version_no + 1 if before else 1,
        enabled=enabled,
        days=days,
    )
    session.add(row)
    session.flush()
    details = {"enabled": enabled, "days": days, "reason": reason}
    record(session, actor, "SET_RETENTION", "retention_settings", row.id, details)


def preview(session: Session, days: int) -> dict[str, int]:
    """What would be deleted now. Nothing is."""
    return dict(session.scalar(select(func.purge_old_data(days))) or {})


def purge_all(engine: Engine, settings: Settings) -> None:
    """The worker calls this every hour. The database lets it through at most once a day for each organisation."""
    with queue_session(engine) as session:
        organisations = session.scalars(select(t.RetentionSetting.organisation_id).distinct()).all()
    for organisation in organisations:
        try:
            with tenant_session(engine, organisation) as session:
                counts = session.scalar(select(func.purge_old_data()))
            if counts is not None:
                log.info("old data was deleted: %s", counts)
            delete_files(engine, settings, organisation)
        except Exception:  # the next organisation is still served, and this one is tried again in an hour
            log.exception("old data could not be deleted")


def delete_files(engine: Engine, settings: Settings, organisation_id: uuid.UUID) -> None:
    """The files of withdrawn documents whose text is gone. The file goes first, so a crash leaves nothing behind."""
    with tenant_session(engine, organisation_id) as session:
        documents = session.scalars(
            select(t.KnowledgeDocument)
            .where(
                t.KnowledgeDocument.status == "REVOKED",
                t.KnowledgeDocument.storage_key.is_not(None),
                ~select(t.KnowledgeChunk.id).where(t.KnowledgeChunk.document_id == t.KnowledgeDocument.id).exists(),
            )
            .with_for_update()
        ).all()
        for document in documents:
            (Path(settings.file_dir) / str(document.storage_key)).unlink(missing_ok=True)
            document.storage_key = None
