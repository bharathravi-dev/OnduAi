"""Offline sources built from dataset.json. The same call always gives the same answer; no network is used."""

import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from app.schemas.contracts import RunMode
from app.tools import contracts as c

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "for",
        "from",
        "in",
        "into",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "to",
        "with",
        "who",
        "which",
        "companies",
        "company",
    ]
)


class FixtureAdapter:
    name = "fixture"
    modes = frozenset({RunMode.FIXTURE})
    reads_elsewhere = False

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or json.loads((Path(__file__).parent / "dataset.json").read_text(encoding="utf-8"))
        self.as_of = date.fromisoformat(data["asOf"])
        self.as_of_time = datetime.combine(self.as_of, time(12), UTC)
        self._companies: list[dict[str, Any]] = data["companies"]
        self._pages: dict[str, dict[str, Any]] = {p["key"]: p for p in data["pages"]}
        self._crm: list[dict[str, str]] = data["crm"]
        self._tools: dict[str, Callable[[Any], c.AdapterResult]] = {
            "web_search": self._web_search,
            "fetch_webpage": self._fetch,
            "search_companies": self._companies_search,
            "get_company_profile": self._profile,
            "search_news": self._news,
            "search_job_postings": self._jobs,
            "search_tenders": self._tenders,
            "search_crm": self._crm_lookup,
        }
        self.people: list[dict[str, Any]] = data["people"]
        self.tools = frozenset(self._tools)
        self.allowed_domains = frozenset(p["domain"] for p in self._pages.values())

    def run(self, ctx: c.TaskContext | None, tool: str, args: c.ApiModel) -> c.AdapterResult:
        return self._tools[tool](args)

    def _web_search(self, args: c.WebSearchArgs) -> c.AdapterResult:
        pages = [p for p in self._pages.values() if not args.domains or p["domain"] in args.domains]
        hits = _ranked(args.query, pages, lambda p: f"{p['title']} {p['text']}")[: args.limit]
        return self._result(hits, lambda p: {"title": p["title"], "url": _url(p), "snippet": p["text"][:200]})

    def _fetch(self, args: c.FetchWebpageArgs) -> c.AdapterResult:
        page = next((p for p in self._pages.values() if _url(p) == args.url), None)
        if page is None:
            raise c.ToolError("SOURCE_UNAVAILABLE", "The page was not found")
        view = {
            "title": page["title"],
            "excerpt": page["text"],
            "publishedAt": page["published"],
            "source": page["key"],
        }
        return c.AdapterResult(view, [_source(page)])

    def _companies_search(self, args: c.SearchCompaniesArgs) -> c.AdapterResult:
        def matches(company: dict[str, Any]) -> bool:
            size = company["employees"]
            return (
                (not args.industries or _any_in(args.industries, company["industry"]))
                and (not args.geographies or _any_in(args.geographies, company["geography"]))
                and (args.min_employees is None or size >= args.min_employees)
                and (args.max_employees is None or size <= args.max_employees)
            )

        found = [co for co in self._companies if matches(co)]
        hits = _ranked(args.query, found, lambda co: f"{co['name']} {co['industry']} {self._text_about(co)}")
        return self._company_result(hits[: args.limit])

    def _profile(self, args: c.CompanyProfileArgs) -> c.AdapterResult:
        hits = [co for co in self._companies if co["domain"] == args.domain]
        if not hits:
            raise c.ToolError("SOURCE_UNAVAILABLE", "No profile for this company")
        result = self._company_result(hits)
        return c.AdapterResult(result.data[0], result.sources)

    def _news(self, args: c.SearchNewsArgs) -> c.AdapterResult:
        pages = [
            p
            for p in self._pages.values()
            if p["type"] == "NEWS" and args.since <= date.fromisoformat(p["published"]) <= args.until
        ]
        hits = _ranked(args.query, pages, lambda p: f"{p['title']} {p['text']}")[: args.limit]
        return self._result(
            hits,
            lambda p: {
                "title": p["title"],
                "url": _url(p),
                "snippet": p["text"][:300],
                "publishedAt": p["published"],
            },
        )

    def _jobs(self, args: c.JobPostingsArgs) -> c.AdapterResult:
        hits = [
            p
            for p in self._pages.values()
            if p["type"] == "JOB_POSTING"
            and p["domain"] == args.domain
            and date.fromisoformat(p["published"]) >= args.since
        ][: args.limit]
        return self._result(hits, lambda p: {"role": p["title"], "postedOn": p["published"], "url": _url(p)})

    def _tenders(self, args: c.TendersArgs) -> c.AdapterResult:
        pages = [p for p in self._pages.values() if p["type"] == "TENDER" and _any_in([args.geography], p["geography"])]
        hits = _ranked(args.query, pages, lambda p: f"{p['title']} {p['text']}")[: args.limit]
        return self._result(hits, lambda p: {"title": p["title"], "deadline": p["deadline"], "url": _url(p)})

    def _crm_lookup(self, args: c.CrmArgs) -> c.AdapterResult:
        return c.AdapterResult(
            [{"relationship": r["relationship"]} for r in self._crm if r["domain"] == args.domain][: args.limit]
        )

    def _text_about(self, company: dict[str, Any]) -> str:
        return " ".join(p["text"] for p in self._pages.values() if p["domain"] == company["domain"])

    def _company_result(self, companies: list[dict[str, Any]]) -> c.AdapterResult:
        data = [
            {
                "name": co["name"],
                "domain": co["domain"],
                "industry": co["industry"],
                "geography": co["geography"],
                "employeeCount": co["employees"],
                "source": co["page"],
            }
            for co in companies
        ]
        return c.AdapterResult(data, [_source(self._pages[co["page"]]) for co in companies])

    @staticmethod
    def _result(pages: list[dict[str, Any]], view: Callable[[dict[str, Any]], dict[str, Any]]) -> c.AdapterResult:
        return c.AdapterResult([view(p) | {"source": p["key"]} for p in pages], [_source(p) for p in pages])


def _url(page: dict[str, Any]) -> str:
    return f"https://{page['domain']}{page['path']}"


def _source(page: dict[str, Any]) -> c.Source:
    published = page["published"]
    return c.Source(
        key=page["key"],
        uri=_url(page),
        title=page["title"],
        source_type=page["type"],
        excerpt=page["text"],
        content_hash=hashlib.sha256(page["text"].encode()).hexdigest(),
        publisher=page["domain"],
        published_at=datetime.fromisoformat(published).replace(tzinfo=UTC) if published else None,
    )


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower())) - _STOP


def _any_in(needles: list[str], value: str) -> bool:
    return any(_words(n) & _words(value) for n in needles)


def _ranked(query: str, items: list[dict[str, Any]], text: Callable[[dict[str, Any]], str]) -> list[dict[str, Any]]:
    """Items sharing at least one word with the query, best first. Sorting is stable, so ties keep file order."""
    wanted = _words(query)
    scored = [(len(wanted & _words(text(i))), i) for i in items]
    return [i for score, i in sorted(scored, key=lambda s: -s[0]) if score]
