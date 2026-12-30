"""One audit record for an action a person took."""

import uuid
from typing import Any

from flask import g, has_request_context
from sqlalchemy.orm import Session

from app.auth.access import Actor
from app.models.tables import AuditLog


def record(
    session: Session, actor: Actor, action: str, kind: str, entity_id: uuid.UUID, details: dict[str, Any]
) -> None:
    trace_id = g.get("trace_id") if has_request_context() else None
    session.add(
        AuditLog(
            organisation_id=actor.organisation_id,
            actor_id=actor.user_id,
            action=action,
            entity_type=kind,
            entity_id=entity_id,
            decision="ALLOW",
            trace_id=trace_id or uuid.uuid4().hex,
            details=details,
        )
    )
