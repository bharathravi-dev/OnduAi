"""Health checks. PostgreSQL is essential; without Redis or Qdrant the API still answers, marked degraded."""

from collections.abc import Callable

import httpx
from flask import current_app
from flask_openapi3 import APIBlueprint, Tag
from sqlalchemy import text

api = APIBlueprint("health", __name__, url_prefix="/health", abp_tags=[Tag(name="Health")])


def _works(check: Callable[[], object]) -> bool:
    try:
        check()
        return True
    except Exception:  # any failure means "not available"
        return False


@api.get("/live", summary="The process is running")
def live():
    return {"status": "ok"}


@api.get("/ready", summary="The dependencies are reachable")
def ready():
    services = current_app.extensions["onduai"]

    def database() -> None:
        with services.engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM alembic_version"))

    checks = {
        "postgres": _works(database),
        "redis": _works(services.redis.ping),
        "qdrant": _works(lambda: httpx.get(f"{services.settings.qdrant_url}/readyz", timeout=2).raise_for_status()),
    }
    status = "ok" if all(checks.values()) else "degraded" if checks["postgres"] else "unavailable"
    return {"status": status, "checks": checks}, 200 if checks["postgres"] else 503
