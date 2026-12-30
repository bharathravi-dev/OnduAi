"""A data source outside the application, reached through MCP. Its answers are data and are checked here."""

import asyncio
import hashlib
import json
import os
from datetime import UTC, date, datetime, time
from typing import Any

from pydantic import Field, ValidationError

from app.plugins.manifest import Installed, ToolServer
from app.schemas.contracts import ApiModel
from app.tools import contracts as c
from app.tools.url_policy import UrlRefused, check_url

SECONDS = 10
SOURCE_TYPES = {  # never COMPANY_SITE: a plugin cannot prove who a company is
    "web_search": "WEB_PAGE",
    "fetch_webpage": "WEB_PAGE",
    "search_news": "NEWS",
    "search_job_postings": "JOB_POSTING",
    "search_tenders": "TENDER",
}


class Item(ApiModel):
    """The standard result. Every tool of every plugin returns {"items": [Item]}."""

    title: str = Field(min_length=1, max_length=300)
    url: str = Field(max_length=2048)
    text: str = Field(min_length=1, max_length=20_000)
    published_at: date | None = None
    deadline: date | None = None


class Items(ApiModel):
    items: list[Item] = Field(max_length=50)


class McpSource:
    reads_elsewhere = False

    def __init__(self, installed: Installed):
        manifest = installed.usable
        if manifest.server is None:
            raise ValueError("not a tool plugin")
        self._server: ToolServer = manifest.server
        self.name = f"plugin:{manifest.name}@{manifest.version}"
        self.modes = frozenset(self._server.modes)
        self.tools = frozenset(manifest.tools)
        self.allowed_domains = frozenset(self._server.domains)

    def run(self, ctx: c.TaskContext | None, tool: str, args: c.ApiModel) -> c.AdapterResult:
        """Only the search arguments leave the application, never who is asking or for which campaign."""
        raw = _wait(self._call(tool, args.model_dump(mode="json", by_alias=True)))
        try:
            items = Items.model_validate(raw).items
        except ValidationError:
            raise c.ToolError("SOURCE_UNAVAILABLE", "The plugin returned data in the wrong format") from None
        sources: list[c.Source] = []
        views: list[dict[str, Any]] = []
        for item in items[: getattr(args, "limit", 1)]:
            try:
                checked = check_url(item.url, self.allowed_domains, None)
            except UrlRefused as exc:
                raise c.ToolError("POLICY_DENIED", f"The plugin returned a refused address: {exc}") from None
            key = f"{checked.canonical} {len(sources)}"
            published = item.published_at
            sources.append(
                c.Source(
                    key=key,
                    uri=checked.canonical,
                    title=item.title,
                    source_type=SOURCE_TYPES[tool],
                    excerpt=item.text,
                    content_hash=hashlib.sha256(item.text.encode()).hexdigest(),
                    publisher=checked.host,
                    published_at=datetime.combine(published, time(), UTC) if published else None,
                )
            )
            views.append(_view(tool, item, checked.canonical) | {"source": key})
        if tool == "fetch_webpage":
            if not views or sources[0].uri != getattr(args, "url", None):
                raise c.ToolError("SOURCE_UNAVAILABLE", "The page was not found")
            return c.AdapterResult(views[0], sources)
        return c.AdapterResult(views, sources)

    def offered(self) -> set[str]:
        return _wait(self._list())

    async def _list(self) -> set[str]:
        async with self._client() as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    async def _call(self, tool: str, args: dict[str, Any]) -> Any:
        async with self._client() as client:
            result = await client.call_tool(tool, args)
        if result.is_error:
            raise c.ToolError("SOURCE_UNAVAILABLE", "The plugin reported an error")
        if result.structured_content is not None:
            return result.structured_content
        return json.loads("".join(getattr(part, "text", "") for part in result.content))

    def _client(self) -> Any:
        return _Connection(self._server)


class _Connection:
    def __init__(self, server: ToolServer):
        self._server = server

    async def __aenter__(self) -> Any:
        # Imported here: the API loads this module at start but seldom needs the library.
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        headers = {}
        if self._server.token_env:
            token = os.environ.get(self._server.token_env)
            if not token:
                raise c.ToolError("AUTH_REQUIRED", f"{self._server.token_env} is not set")
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx2.AsyncClient(headers=headers, timeout=SECONDS, trust_env=False)
        self._client = Client(streamable_http_client(self._server.url, http_client=self._http))
        try:
            return await self._client.__aenter__()
        except BaseException:
            await self._http.aclose()
            raise

    async def __aexit__(self, *error: Any) -> None:
        try:
            await self._client.__aexit__(*error)
        finally:
            await self._http.aclose()


def _wait(work: Any) -> Any:
    async def limited() -> Any:
        async with asyncio.timeout(SECONDS):
            return await work

    try:
        return asyncio.run(limited())
    except c.ToolError:
        raise
    except Exception as exc:
        found = _tool_error(exc)
        raise found or c.ToolError("SOURCE_UNAVAILABLE", "The plugin's server did not answer correctly") from exc


def _tool_error(exc: BaseException) -> c.ToolError | None:
    if isinstance(exc, c.ToolError):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        return next((e for e in map(_tool_error, exc.exceptions) if e), None)
    return None


def _view(tool: str, item: Item, url: str) -> dict[str, Any]:
    """The same fields as the application's own source for this tool, so agents see no difference."""
    published = item.published_at.isoformat() if item.published_at else None
    if tool == "search_job_postings":
        return {"role": item.title, "postedOn": published, "url": url}
    if tool == "search_tenders":
        return {"title": item.title, "deadline": item.deadline.isoformat() if item.deadline else None, "url": url}
    if tool == "fetch_webpage":
        return {"title": item.title, "excerpt": item.text, "publishedAt": published}
    if tool == "search_news":
        return {"title": item.title, "url": url, "snippet": item.text[:300], "publishedAt": published}
    return {"title": item.title, "url": url, "snippet": item.text[:200]}


def sample_arguments(tool: str, domain: str) -> dict[str, Any]:
    """What the contract test sends."""
    samples: dict[str, dict[str, Any]] = {
        "web_search": {"query": "cloud", "limit": 5},
        "search_news": {"query": "cloud", "since": "2020-01-01", "until": date.today().isoformat(), "limit": 5},
        "search_job_postings": {"domain": domain, "since": "2020-01-01", "limit": 5},
        "search_tenders": {"query": "cloud", "geography": "India", "limit": 5},
        "fetch_webpage": {"url": f"https://{domain}/"},
    }
    return samples[tool]
