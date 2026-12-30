"""Fictional professional records. A real source needs an approved provider and its own adapter."""

import hashlib
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine

from app.db import tenant_session
from app.models.tables import Company
from app.schemas.contracts import RunMode
from app.tools import contracts as c


class PeopleAdapter:
    name = "fixture-people"
    modes = frozenset({RunMode.FIXTURE})
    tools = frozenset({"find_decision_makers"})
    allowed_domains: frozenset[str] = frozenset()
    reads_elsewhere = False

    def __init__(self, engine: Engine, people: list[dict[str, Any]]):
        self._engine, self._people = engine, people

    def run(self, ctx: c.TaskContext, tool: str, args: Any) -> c.AdapterResult:
        with tenant_session(self._engine, ctx.organisation_id) as session:
            company = session.get(Company, args.company_id)
        if company is None:
            raise c.ToolError("VALIDATION_ERROR", "The company was not found")
        data, sources = [], []
        for person in [p for p in self._people if p["domain"] == company.canonical_domain][: args.limit]:
            url = f"https://{person['domain']}{person['path']}"
            text = (
                f"{person['name']}, {person['designation']}, {person['department']} at {company.legal_name}. "
                f"Page last confirmed on {person['confirmed']}."
            )
            data.append(
                {
                    "name": person["name"],
                    "designation": person["designation"],
                    "department": person["department"],
                    "profileUrl": url,
                    "confirmedOn": person["confirmed"],
                    "source": url,
                }
            )
            sources.append(
                c.Source(
                    key=url,
                    uri=url,
                    title=f"{person['designation']} at {company.legal_name}",
                    source_type="PROFESSIONAL_PROFILE",
                    excerpt=text,
                    content_hash=hashlib.sha256(text.encode()).hexdigest(),
                    publisher=person["domain"],
                    published_at=datetime.fromisoformat(person["confirmed"]).replace(tzinfo=UTC),
                )
            )
        return c.AdapterResult(data, sources)
