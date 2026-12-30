"""Every built-in source of the gateway, in one place."""

from sqlalchemy import Engine

from app.config import Settings
from app.knowledge.index import KnowledgeIndex
from app.tools.contracts import Adapter
from app.tools.fixtures.adapter import FixtureAdapter
from app.tools.fixtures.people import PeopleAdapter
from app.tools.internal import InternalAdapter


def built_in(engine: Engine, index: KnowledgeIndex, settings: Settings) -> list[Adapter]:
    fixture = FixtureAdapter()
    sources: list[Adapter] = [fixture, PeopleAdapter(engine, fixture.people), InternalAdapter(engine, index)]
    if settings.data_mode == "live":
        from app.tools.web import ClaudeWeb

        sources.append(ClaudeWeb(engine, settings))
    return sources
