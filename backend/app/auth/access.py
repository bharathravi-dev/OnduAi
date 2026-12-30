"""Who is calling, and what their role allows. Tenant and role come from the database, never the request."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from functools import wraps
from typing import Any

from flask import current_app, g, request
from sqlalchemy import select

from app.api.errors import ApiError
from app.auth.tokens import InvalidToken
from app.db import sign_in_session
from app.models.tables import User


class Role(StrEnum):
    ADMIN = "ADMIN"
    SALES = "SALES"
    VIEWER = "VIEWER"


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    organisation_id: uuid.UUID
    display_name: str
    role: Role


def authenticate() -> Actor:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "Sign in first")
    services = current_app.extensions["onduai"]
    try:
        subject = services.tokens.subject(token)
    except InvalidToken:
        raise ApiError(401, "The sign-in token is invalid or expired") from None
    with sign_in_session(services.engine, subject) as session:
        users = session.scalars(select(User).where(User.oidc_subject == subject, User.active)).all()
        if len(users) != 1:  # none, or an ambiguous membership
            raise ApiError(403, "This account has no active membership")
        user = users[0]
        return Actor(user.id, user.organisation_id, user.display_name, Role(user.role))


def require(*roles: Role) -> Callable[..., Any]:
    """Sign-in is always required. With no roles listed, any signed-in user may call the route."""

    def decorate(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def guarded(*args: Any, **kwargs: Any) -> Any:
            g.actor = authenticate()
            if roles and g.actor.role not in roles:
                raise ApiError(403, "Your role does not allow this")
            return view(*args, **kwargs)

        return guarded

    return decorate
