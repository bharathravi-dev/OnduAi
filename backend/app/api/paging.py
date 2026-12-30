"""Cursor paging. A cursor works only for the organisation and filters it was made for."""

import base64
import hashlib
import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from flask import g, request
from pydantic import Field
from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.schemas.contracts import ApiModel


class PageQuery(ApiModel):
    cursor: str | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 20


def page(
    session: Session, query: PageQuery, statement: Select[*tuple[Any, ...]], order: Any, row_id: Any
) -> tuple[Any, Any, int]:
    """Highest value of `order` first (a time or a number). Returns the rows, the next cursor and the total."""
    bound = json.dumps([str(g.actor.organisation_id), query.model_dump(mode="json", exclude={"cursor", "limit"})])
    scope = hashlib.sha256(bound.encode()).hexdigest()[:16]
    total = session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    if query.cursor:
        try:
            made_for, when, last = json.loads(base64.urlsafe_b64decode(query.cursor))
            after = (Decimal(when[1:]) if when[0] == "#" else datetime.fromisoformat(when), uuid.UUID(last))
        except (ArithmeticError, IndexError, KeyError, ValueError, TypeError):
            raise ApiError(422, "The cursor is not valid") from None
        if made_for != scope:
            raise ApiError(422, "The cursor belongs to another list")
        statement = statement.where(tuple_(order, row_id) < after)
    rows = session.execute(
        statement.add_columns(order.label("page_at"), row_id.label("page_id"))
        .order_by(order.desc(), row_id.desc())
        .limit(query.limit + 1)
    ).all()
    more, rows = len(rows) > query.limit, rows[: query.limit]
    cursor = None
    if more:
        last_row = rows[-1]
        cursor = base64.urlsafe_b64encode(
            json.dumps([scope, _text(last_row.page_at), str(last_row.page_id)]).encode()
        ).decode()
    return rows, cursor, total


def _text(value: datetime | Decimal) -> str:
    return f"#{value}" if isinstance(value, Decimal) else value.isoformat()


def idempotency_key() -> str:
    key = request.headers.get("Idempotency-Key", "")
    if not 8 <= len(key) <= 200:
        raise ApiError(422, "Send an Idempotency-Key header of 8 to 200 characters")
    return key
