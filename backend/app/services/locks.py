"""One transaction at a time for a named thing in one organisation."""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def lock(session: Session, organisation_id: uuid.UUID, name: str) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"{organisation_id}:{name}"})
