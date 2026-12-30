"""Find: turn a business domain into internet searches, and their results into a list of companies.

Python writes the searches and sorts the results, so the same request always searches for the same things.
"""

import re
from dataclasses import dataclass
from typing import Any

NO_NAME = frozenset({"the", "and", "ltd", "limited", "inc", "company", "group"})


@dataclass(frozen=True)
class Search:
    tool: str
    args: dict[str, Any]
    why: str

    @property
    def text(self) -> str:
        return str(self.args["query"])


def searches(request: dict[str, Any], year: int, tools: frozenset[str]) -> list[Search]:
    domain, place, need = request["businessDomain"], request["place"] or "", request["need"] or ""

    def query(*words: str) -> str:
        return re.sub(r"\s+", " ", " ".join(words)).strip()[:500]

    limit = request["limit"]
    planned = [
        Search("web_search", {"query": query(domain, "companies", place), "limit": limit}, "Companies in this domain"),
        Search(
            "web_search",
            {"query": query(domain, "company", place, need or "technology", "plans", str(year)), "limit": limit},
            "Companies with this need",
        ),
        Search(
            "web_search",
            {"query": query(domain, place, need, "expansion investment hiring news", str(year)), "limit": limit},
            "Events that show a need now",
        ),
        Search(
            "web_search",
            {"query": query("open tender", domain, place, need, str(year)), "limit": limit},
            "Open tenders",
        ),
    ]
    if "search_companies" in tools:
        listed = {"query": query(domain, need), "industries": [domain], "geographies": [place] if place else []}
        planned[0] = Search("search_companies", listed | {"limit": limit}, "Companies in this domain")
    return planned


def sort_results(found: list[tuple[Search, list[dict[str, Any]]]], limit: int) -> dict[str, Any]:
    """`found` items carry `kind`, `site`, `title`, `url`, `text`, `publishedAt` and `evidenceId`.

    A company is listed only for a page on its own site. Everything else is shown as a page about it, or on its own.
    """
    companies: dict[str, dict[str, Any]] = {}
    pages: dict[str, dict[str, Any]] = {}
    a_list_decides = any(search.tool == "search_companies" for search, _items in found)
    for search, items in found:
        for item in items:
            listed = search.tool == "search_companies"
            if item["kind"] == "COMPANY_SITE" and (listed or not a_list_decides):
                if any(item["site"] == s or item["site"].endswith("." + s) for s in companies):
                    continue
                companies[item["site"]] = {
                    "name": item["name"],
                    "domain": item["site"],
                    "industry": item.get("industry"),
                    "place": item.get("place"),
                    **_view(item),
                    "pages": [],
                }
            else:
                pages.setdefault(item["url"], _view(item) | {"site": item["site"], "name": item["name"]})
    others = []
    for page in pages.values():
        about = [co for co in companies.values() if _about(page, co)]
        for company in about:
            company["pages"].append({k: v for k, v in page.items() if k not in ("site", "name")})
        if not about:
            others.append({k: v for k, v in page.items() if k not in ("site", "name")})
    # A company with a recent event is worth a look first. Sorting keeps the order of the search otherwise.
    best = sorted(companies.values(), key=lambda co: -len(co["pages"]))[:limit]
    return {"companies": best, "others": others[:20]}


def _view(item: dict[str, Any]) -> dict[str, Any]:
    return {k: item[k] for k in ("title", "url", "kind", "text", "publishedAt", "evidenceId")}


def _about(page: dict[str, Any], company: dict[str, Any]) -> bool:
    if page["site"] == company["domain"] or page["site"].endswith("." + company["domain"]):
        return True
    words = [w for w in re.findall(r"[a-z0-9]+", company["name"].lower()) if w not in NO_NAME][:2]
    text = f" {' '.join(re.findall(r'[a-z0-9]+', (page['title'] + ' ' + page['text'] + ' ' + page['name']).lower()))} "
    return bool(words) and f" {' '.join(words)} " in text
