"""Shared column and constraint helpers.

Every business table carries organisation_id and a unique (organisation_id, id). Foreign keys between
business tables include organisation_id, so a row can never point at another tenant's row.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    MetaData,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

Json = Annotated[dict[str, Any], mapped_column(JSONB)]
When = Annotated[datetime, mapped_column(DateTime(timezone=True))]


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class CreatedAt:
    created_at: Mapped[When] = mapped_column(server_default=func.now())


class Timestamps(CreatedAt):
    updated_at: Mapped[When] = mapped_column(server_default=func.now(), onupdate=func.now())


class Tenant:
    """organisation_id for every tenant table, including link tables."""

    @declared_attr
    def organisation_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(ForeignKey("organisations.id"), nullable=False)


class Entity(Tenant):
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"))


def owned(*args: Any) -> tuple[Any, ...]:
    """Table args for an Entity: the unique key that tenant-scoped foreign keys point to, plus the rest."""
    return (UniqueConstraint("organisation_id", "id"), *args)


def ref(column: str, table: str, **options: Any) -> ForeignKeyConstraint:
    """A foreign key that also matches the tenant."""
    return ForeignKeyConstraint(["organisation_id", column], [f"{table}.organisation_id", f"{table}.id"], **options)


def one_of(column: str, *values: str) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=column)


def between(column: str, low: int, high: int) -> CheckConstraint:
    return CheckConstraint(f"{column} BETWEEN {low} AND {high}", name=column)
