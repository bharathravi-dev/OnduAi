"""The Flask application factory."""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

import redis
from flask import Response, g, request
from flask_openapi3 import Info, OpenAPI
from sqlalchemy import Engine

from app import tracing
from app.api import errors, health
from app.api.v1 import (
    account,
    agents,
    assist,
    campaigns,
    conversations,
    find,
    knowledge,
    leads,
    model_settings,
    notices,
    opportunities,
    outreach,
    plugins,
    profiles,
    retention,
    watchlists,
)
from app.auth.tokens import TokenVerifier
from app.config import Settings, get_settings
from app.db import make_engine


@dataclass(frozen=True)
class Services:
    settings: Settings
    engine: Engine
    redis: redis.Redis
    tokens: TokenVerifier


def create_app(settings: Settings | None = None) -> OpenAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = OpenAPI(
        __name__,
        info=Info(title="OnduAI API", version="0.1.0"),
        security_schemes={"bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
        validation_error_callback=errors.validation_response,
        doc_ui=settings.app_env != "production",
    )
    tracing.start(settings, "api")
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
    app.extensions["onduai"] = Services(
        settings=settings,
        engine=make_engine(settings.database_url.get_secret_value()),
        redis=redis.Redis.from_url(settings.redis_url.get_secret_value(), socket_timeout=2, socket_connect_timeout=2),
        tokens=TokenVerifier(settings),
    )

    @app.before_request
    def _trace() -> None:
        trace_id = uuid.uuid4()
        g.trace_id = trace_id.hex
        if request.url_rule and not request.path.startswith("/health"):
            route = request.url_rule.rule
            fields: dict[str, Any] = {"http.request.method": request.method, "http.route": route}
            g.span = tracing.begin(f"{request.method} {route}", trace_id, **fields)
        if request.is_json and request.content_length:
            request.get_json()  # broken JSON is a 400; readable but wrong data is a 422

    @app.after_request
    def _headers(response: Response) -> Response:
        response.headers["X-Trace-Id"] = g.get("trace_id", "")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.after_request
    def _end_trace(response: Response) -> Response:
        # The pattern of the address, not the address: that holds IDs and search words.
        if span := g.pop("span", None):
            span.set_attribute("http.response.status_code", response.status_code)
            if response.status_code >= 500:
                tracing.fail(span, str(response.status_code))
            span.end()
        return response

    errors.register(app)
    for blueprint in (
        health.api,
        account.api,
        agents.api,
        find.api,
        campaigns.api,
        opportunities.api,
        knowledge.api,
        leads.api,
        profiles.api,
        retention.api,
        plugins.api,
        model_settings.api,
        assist.api,
        outreach.api,
        conversations.api,
        watchlists.api,
        notices.api,
    ):
        app.register_api(blueprint)
    return app
