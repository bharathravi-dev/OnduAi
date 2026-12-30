"""Database sessions. Each transaction is bound to one organisation, which row-level security enforces."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session


def make_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)


@contextmanager
def tenant_session(engine: Engine, organisation_id: uuid.UUID) -> Iterator[Session]:
    """One transaction limited to one organisation. Commits on success, rolls back on error."""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("SELECT set_config('app.organisation_id', :org, true)"), {"org": str(organisation_id)})
        yield session


@contextmanager
def queue_session(engine: Engine) -> Iterator[Session]:
    """For the worker only: sees the job queue and the deletion settings of every organisation, and nothing else."""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("SELECT set_config('app.job_queue', 'on', true)"))
        yield session


@contextmanager
def sign_in_session(engine: Engine, subject: str) -> Iterator[Session]:
    """Used once per request, before the organisation is known: sees only this subject's own user rows."""
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT set_config('app.auth_subject', :sub, true)"), {"sub": subject})
        yield session
