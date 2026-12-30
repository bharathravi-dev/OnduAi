"""Canned model answers for development, tests and the demo. No model is called and nothing is learned.

Each agent has a short script: it yields the tools to call, receives their results and returns the answer.
The scripts go through the same runtime, tools and checks as a real model, so only this file is replaced
when a provider is set. They know simple English keywords, not the sample companies.
"""

import json
import re
from collections.abc import AsyncGenerator, Callable, Generator
from datetime import date, timedelta
from typing import Any

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

from app.orchestration.plan import stages

Json = dict[str, Any]
Calls = list[tuple[str, Json]]
Script = Generator[Calls, list[Any], Json]

COMMON = frozenset({"the", "and", "for", "with", "that", "its", "has", "have", "will", "from", "into", "this", "new"})
GENERIC = frozenset({"ficti", "servi"})  # in every service description
SKILL_TOOLS = ("load_skill", "load_skill_resource")
DENIAL = re.compile(r"\b(incorrect|untrue|no such|not planned|denie[sd])\b", re.I)
PLACES = ("India", "Singapore")
MONTHS = [date(2000, m, 1).strftime("%B") for m in range(1, 13)]
DAY = re.compile(rf"\b(\d{{1,2}}) ({'|'.join(MONTHS)}) (\d{{4}})")
LABEL = re.compile(r"[*-]*\s*(Industries|Technologies|Problems(?: solved)?)\**\s*:\**\s*")
KINDS = (  # first match wins
    ("FUNDING", ("funding", "raised", "investment round")),
    ("LEADERSHIP", ("appoints", "appointed", "new chief")),
    ("TRANSFORMATION", ("modernis", "moderniz", "transformation", "rebuild")),
    ("EXPANSION", ("expand", "expansion", "new regions")),
)


class CannedModel(BaseLlm):
    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        # The script is replayed from the start with the tool results so far, so the model keeps no state.
        payload, results = _history(llm_request.contents)
        script = SCRIPTS[_agent_code(llm_request)](payload["request"], payload["records"])
        reply = _read_skill(llm_request) or _advance(script, results)
        if isinstance(reply, dict):
            parts = [types.Part(text=json.dumps(reply))]
        else:
            parts = [types.Part(function_call=types.FunctionCall(name=name, args=args)) for name, args in reply]
        yield LlmResponse(content=types.Content(role="model", parts=parts))


def _read_skill(request: LlmRequest) -> Calls:
    """In BMAD mode, open the skill and its files before the work, as the instruction asks a real model to do."""
    found = re.search(r"in the skill `([^`]+)`\. Load it first(?:, then read (.+?) in it)?\.", _system(request))
    if found is None:
        return []
    opened = {
        str((p.function_call.args or {}).get("file_path", "SKILL.md"))
        for content in request.contents
        for p in content.parts or []
        if p.function_call and p.function_call.name in SKILL_TOOLS
    }
    if "SKILL.md" not in opened:
        return [("load_skill", {"skill_name": found[1]})]
    files = re.findall(r"`([^`]+)`", found[2] or "")
    return [("load_skill_resource", {"skill_name": found[1], "file_path": f}) for f in files if f not in opened]


def _system(request: LlmRequest) -> str:
    return str(request.config.system_instruction)


def _agent_code(request: LlmRequest) -> str:
    found = re.search(r"Agent code: (AG-\d{3})", _system(request))
    if found is None:
        raise ValueError("the instruction does not name an agent")
    return found[1]


def _history(contents: list[types.Content]) -> tuple[Json, list[list[Any]]]:
    payload: Json | None = None
    results: list[list[Any]] = []
    for content in contents:
        parts = content.parts or []
        answers = [
            p.function_response.response
            for p in parts
            if p.function_response and p.function_response.name not in SKILL_TOOLS
        ]
        if answers:
            results.append([(a or {}).get("data") for a in answers])
        elif payload is None and parts and parts[0].text:
            payload = json.loads(parts[0].text)
    if payload is None:
        raise ValueError("the request has no payload")
    return payload, results


def _advance(script: Script, results: list[list[Any]]) -> Json | Calls:
    try:
        calls = next(script)
        for answers in results:
            calls = script.send(answers)
    except StopIteration as done:
        return done.value
    return calls


# --- Scripts --------------------------------------------------------------------------------------


def _plan(request: Json, records: Json) -> Script:
    yield from ()
    return {
        "stages": [
            {"agentId": code, "dependsOn": sorted(needs), "reason": "Part of the fixed order"}
            for code, needs in stages(request["enabledOptionalAgents"]).items()
        ],
        "maxCompanies": request["maxCompanies"],
        "stopConditions": ["Budget or time is used up", "The user cancels"],
    }


def _knowledge(request: Json, records: Json) -> Script:
    if request["mode"] == "INGEST":
        return (yield from _ingest(request))
    version = request["capabilityVersionId"]
    services, passages = yield [
        ("get_capability_profile", {"capabilityVersionId": version}),
        ("search_knowledge_base", {"query": request["query"][:500], "capabilityVersionId": version}),
    ]
    gaps = [] if services else ["No approved service was found"]
    for service in services or []:
        offered = _stems(f"{service['serviceName']} {service['description']}") - GENERIC
        for passage in passages or []:
            if len(offered & _stems(passage["excerpt"])) >= 3:
                service["evidenceIds"].append(passage["evidenceId"])
    if not passages:
        gaps.append("No approved document describes these services")
    return {"capabilities": services or [], "gaps": gaps}


def _discovery(request: Json, records: Json) -> Script:
    profile, limit = request["profile"], request["limit"]
    if not limit:
        return {"candidates": [], "unresolvedCandidates": [], "queriesUsed": []}
    if records.get("picked"):
        # The pages are read again, because the search kept only their first lines.
        chosen = [p for p in records["picked"] if p["domain"] not in request["excludedDomains"]][:limit]
        read = yield [("fetch_webpage", {"url": p["url"]}) for p in chosen]
        picked = [
            {
                "name": p["name"],
                "domain": p["domain"],
                "industry": p["industry"],
                "geography": p["place"],
                "employeeCount": None,
                "discoveryReason": "Chosen by a person from an internet search",
                "evidenceIds": sorted({p["evidenceId"], page["evidenceId"]}),
            }
            for p, page in zip(chosen, read, strict=True)
            if page
        ]
        return {"candidates": picked, "unresolvedCandidates": [], "queriesUsed": []}
    query = " ".join([*profile["industries"], *profile["businessChallenges"]])[:400] or request["objective"][:400]
    wide = f"{query} {' '.join(profile['geographies'])}"[:500]
    companies, pages = yield [
        (
            "search_companies",
            {
                "query": query,
                "industries": profile["industries"],
                "geographies": profile["geographies"],
                "minEmployees": profile["minEmployees"],
                "maxEmployees": profile["maxEmployees"],
                "limit": min(limit, 50),
            },
        ),
        ("web_search", {"query": wide, "limit": 20}),
    ]
    found = [c for c in companies or [] if c["domain"] not in request["excludedDomains"]]
    known = (yield [("search_crm", {"domain": c["domain"]}) for c in found[:10]]) if found else []
    candidates = []
    for i, c in enumerate(found):
        reason = f"{c['industry']} company in {c['geography']} with {c['employeeCount']} employees"
        if i < len(known) and known[i]:
            reason += "; already in the CRM"
        candidates.append(
            {
                "name": c["name"],
                "domain": c["domain"],
                "industry": c["industry"],
                "geography": c["geography"],
                "employeeCount": c["employeeCount"],
                "discoveryReason": reason,
                "evidenceIds": [c["evidenceId"]],
            }
        )
    listed = {c["domain"] for c in companies or []}
    others = [
        {
            "name": p["title"].removeprefix("About "),
            "reason": "Outside the customer profile",
            "evidenceIds": [p["evidenceId"]],
        }
        for p in pages or []
        if p["title"].startswith("About ") and p["url"].split("/")[2] not in listed
    ]
    return {"candidates": candidates, "unresolvedCandidates": others, "queriesUsed": [query, wide]}


def _research(request: Json, records: Json) -> Script:
    as_of = date.fromisoformat(request["asOf"][:10])
    words = _name_words(request["domain"])
    profile, news = yield [
        ("get_company_profile", {"companyId": request["companyId"], "domain": request["domain"]}),
        (
            "search_news",
            {"query": words, "since": str(as_of - timedelta(days=730)), "until": str(as_of), "limit": 10},
        ),
    ]
    overview, gaps = [], ["No statement about current technology was found"]
    if profile:
        text = f"{profile['name']} is a {profile['industry'].lower()} company in {profile['geography']}"
        overview.append(_statement(f"{text} with about {profile['employeeCount']} employees", [profile["evidenceId"]]))
    else:
        gaps.append("No company profile was found")
    recent = [_statement(a["snippet"], a["evidenceIds"]) for a in _articles(news, words)]
    return {
        "companyId": request["companyId"],
        "overview": overview,
        "products": [],
        "technologies": [],
        "recentDevelopments": recent,
        "businessChallenges": [],
        "growthInitiatives": [],
        "gaps": gaps,
    }


def _signals(request: Json, records: Json) -> Script:
    as_of = date.fromisoformat(request["asOf"][:10])
    words = _name_words(request["domain"])
    since = as_of - timedelta(days=request["lookbackDays"])
    news, jobs, own = yield [
        # Older news is read too, so that a stale event is shown as stale instead of being missed.
        (
            "search_news",
            {"query": words, "since": str(as_of - timedelta(days=730)), "until": str(as_of), "limit": 10},
        ),
        ("search_job_postings", {"domain": request["domain"], "since": str(since), "limit": 5}),
        ("web_search", {"query": words, "domains": [request["domain"]], "limit": 5}),
    ]
    place = next((p for p in PLACES if any(p in w["snippet"] for w in own or [])), None)
    signals, gaps = [], []
    if place:
        [tenders] = yield [("search_tenders", {"query": words, "geography": place, "limit": 5})]
        live = [t for t in tenders or [] if _names(words, t["title"]) and t["deadline"] >= str(as_of)]
        if live:
            notices = yield [("fetch_webpage", {"url": t["url"]}) for t in live]
            for tender, page in zip(live, notices, strict=True):
                if page:
                    signals.append(
                        _signal(
                            request,
                            "PROCUREMENT",
                            tender["title"],
                            page["excerpt"],
                            page["publishedAt"],
                            95,
                            [tender["evidenceId"]],
                            "The buyer has asked for proposals",
                        )
                    )
    for a in _articles(news, words):
        if DENIAL.search(a["snippet"]):
            gaps.append(f"The company disputes a report: {a['title']}")
            continue
        kind = next((k for k, marks in KINDS if any(m in a["snippet"].lower() for m in marks)), "OTHER")
        kind = "EXPANSION" if kind == "OTHER" and "expand" in a["title"].lower() else kind
        day = _event_day(a["snippet"]) or a["publishedAt"]
        strength = 85 if len(a["evidenceIds"]) > 1 else 70
        signals.append(
            _signal(
                request,
                kind,
                a["title"],
                a["snippet"],
                day,
                strength,
                a["evidenceIds"],
                "The announced change may need outside engineering help",
            )
        )
    for job in jobs or []:
        text = f"The company is hiring: {job['role']}"
        signals.append(
            _signal(
                request,
                "HIRING",
                f"Hiring: {job['role']}",
                text,
                job["postedOn"],
                60,
                [job["evidenceId"]],
                "Open roles may point to a capacity gap",
            )
        )
    wanted = request["signalTypes"]
    signals = [s for s in signals if not wanted or s["signalType"] in wanted][: request["limit"]]
    return {"signals": signals, "gaps": gaps or ([] if signals else ["No dated event was found"])}


def _verification(request: Json, records: Json) -> Script:
    claims = request["claims"]
    if not claims:
        return {"results": []}
    checked = yield [("verify_source", {"claimId": c["claimId"], "evidenceIds": c["evidenceIds"]}) for c in claims]
    pages = {s["evidenceId"]: s for r in checked if r for s in r["sources"] if s["excerpt"]}
    denials = {i: s for i, s in pages.items() if DENIAL.search(s["excerpt"])}
    results = []
    for claim, result in zip(claims, checked, strict=True):
        sources = [s for s in (result or {"sources": []})["sources"] if s["excerpt"]]
        wanted = _stems(claim["text"])
        support = [s for s in sources if len(wanted & _stems(f"{s['title']} {s['excerpt']}")) >= 0.6 * len(wanted)]
        against = []
        if not DENIAL.search(claim["text"]):
            against = [
                i
                for i, s in denials.items()
                if i not in claim["evidenceIds"] and len(wanted & _stems(s["excerpt"])) >= 4
            ]
        dates = [s["publishedAt"][:10] for s in sources if s["publishedAt"]]
        old = date.fromisoformat(request["asOf"][:10]) - timedelta(days=90)
        recency = "UNKNOWN" if not dates else "CURRENT" if max(dates) >= str(old) else "STALE"
        status = "CONTRADICTED" if against else "VERIFIED" if support else "UNVERIFIED"
        reason = {
            "CONTRADICTED": "The company's own statement says otherwise",
            "VERIFIED": "The saved source text says the same",
            "UNVERIFIED": "The saved source text does not say this",
        }[status]
        results.append(
            {
                "claimId": claim["claimId"],
                "status": status,
                "confidence": None,
                "supportingEvidenceIds": [s["evidenceId"] for s in support],
                "contradictingEvidenceIds": against,
                "reason": reason,
                "recency": recency,
            }
        )
    return {"results": results}


def _matching(request: Json, records: Json) -> Script:
    [services] = yield [("get_capability_profile", {"capabilityVersionId": request["capabilityVersionId"]})]
    matches = []
    for signal in records["signals"]:
        wanted = _stems(f"{signal['title']} {signal['description']}")
        ranked = []
        for s in services or []:
            offered = " ".join([s["serviceName"], s["description"], *s["technologies"], *s["businessProblemsSolved"]])
            ranked.append((len(wanted & (_stems(offered) - GENERIC)), s))
        shared, best = max(ranked, key=lambda r: r[0], default=(0, None))
        if best is None or shared < 2:
            continue
        name = best["serviceName"]
        matches.append(
            {
                "signalId": signal["signalId"],
                "serviceId": best["serviceId"],
                "matchScore": min(50 + 10 * shared, 90),
                "matchingReason": f"“{signal['title']}” may need {name.lower()}: {best['description']}",
                "proposedSolution": f"A short assessment by the {name.lower()} team",
                "potentialBusinessValue": "Less delivery risk for the announced work; to be confirmed with the company",
                "evidenceIds": [*signal["evidenceIds"], *best["evidenceIds"]],
                "caseStudyReferences": best["caseStudyReferences"],
                "unverifiedAssumptions": ["The company is open to outside help", "Budget is unknown"],
            }
        )
    return {"matches": matches, "noMatchReason": None if matches else "No approved service fits these events"}


def _scoring(request: Json, records: Json) -> Script:
    factors = request["factors"]
    [score] = yield [
        (
            "calculate_opportunity_score",
            {
                "factors": [{"factor": f["factor"], "value": f["value"]} for f in factors],
                "scoringConfigVersionId": request["scoringConfigVersionId"],
                "companyId": request["companyId"],
                "signalId": request["signalId"],
                "serviceId": request["serviceId"],
            },
        )
    ]
    unknown = [f["factor"] for f in factors if f["value"] is None]
    text = f"Score {score['score']} from six weighted factors."
    if unknown:
        text += f" Unknown, so counted as zero: {', '.join(unknown).replace('_', ' ').lower()}."
    return {
        "factors": factors,
        **score,
        "explanation": text,
        "recommendedAction": "Find the right contact and confirm the need in a first call",
    }


def _ingest(request: Json) -> Script:
    """A section becomes a service only if it says what it is for. Everything else is named as a gap."""
    [passages] = yield [
        ("search_knowledge_base", {"query": request["query"], "capabilityVersionId": None, "limit": 50})
    ]
    services: dict[str, Json] = {}
    gaps = []
    for passage in sorted(passages or [], key=lambda p: (p["document"], p["headings"], p["evidenceId"])):
        name = passage["headings"][-1].strip() if passage["headings"] else passage["document"]
        plain, lists = _labelled(passage["excerpt"])
        if not any(lists.values()) or not plain:
            gaps.append(f"“{name}” names no industry, technology or problem, so it was left out")
        elif name.lower() in services:
            gaps.append(f"“{name}” is described more than once; the first description was used")
        else:
            services[name.lower()] = {
                "serviceId": None,
                "serviceName": name,
                "description": plain[:1000],
                "targetIndustries": lists["industries"],
                "technologies": lists["technologies"],
                "businessProblemsSolved": lists["problems"],
                "caseStudyReferences": [],
                "evidenceIds": [passage["evidenceId"]],
            }
    return {"capabilities": list(services.values()), "gaps": gaps or ([] if services else ["No text was found"])}


def _profile(request: Json, records: Json) -> Script:
    [services] = yield [("get_capability_profile", {"capabilityVersionId": request["capabilityVersionId"]})]
    wanted = _stems(request["objective"])
    named = [
        s
        for s in services or []
        if wanted & (_stems(" ".join([s["serviceName"], *s["targetIndustries"], *s["technologies"]])) - GENERIC)
    ]
    used = named or services or []

    def collect(key: str) -> list[str]:
        return list(dict.fromkeys(v for s in used for v in s[key]))

    size = re.search(r"(?:more than|over|at least|above) ([\d,]+)", request["objective"], re.I)
    places = request["preferredGeographies"] or [p for p in PLACES if p.lower() in request["objective"].lower()]
    questions = [] if places else ["Which countries should the companies be in?"]
    if size is None:
        questions.append("Is there a smallest or largest company size?")
    if not named:
        questions.append("Which of the approved services matters most? The objective names none, so all were used.")
    return {
        "profile": {
            "industries": collect("targetIndustries"),
            "geographies": places,
            "minEmployees": int(size[1].replace(",", "")) if size else None,
            "maxEmployees": None,
            "technologies": [],
            "businessChallenges": collect("businessProblemsSolved"),
            "buyingSignalTypes": ["HIRING", "EXPANSION", "PROCUREMENT", "TRANSFORMATION"],
            "exclusions": request["constraints"],
        },
        "rationale": f"Based on the approved services: {', '.join(s['serviceName'] for s in used) or 'none'}",
        "clarifications": questions,
    }


def _contacts(request: Json, records: Json) -> Script:
    roles = ["Head of Technology", "Head of Applications", "Head of Cloud Platforms"]
    [people] = yield [
        ("find_decision_makers", {"companyId": request["companyId"], "roles": roles, "limit": request["limit"]})
    ]
    return {
        "contacts": [
            {
                "name": p["name"],
                "designation": p["designation"],
                "department": p["department"],
                "professionalProfileUrl": p["profileUrl"],
                "relevanceReason": f"This role usually decides on such work: {request['opportunityContext'][:200]}",
                "evidenceIds": [p["evidenceId"]],
                "confidence": None,
            }
            for p in people or []
        ],
        "roleSuggestions": [] if people else roles[:1],
    }


def _competitors(request: Json, records: Json) -> Script:
    company = records["companyName"]
    [pages] = yield [("web_search", {"query": f"{company} vendor customer story", "limit": 10})]
    vendors = []
    for page in pages or []:
        found = re.match(rf"(.{{3,80}}?) (?:has run|runs|supplies|supports) .*{re.escape(company)}", page["snippet"])
        if found:
            vendors.append(
                {
                    "name": found[1],
                    "relationship": "DOCUMENTED",
                    "description": page["snippet"],
                    "evidenceIds": [page["evidenceId"]],
                }
            )
    gaps = [] if vendors else ["No public page names a vendor of this company"]
    return {"vendors": vendors, "differentiators": [], "gaps": gaps}


def _outreach(request: Json, records: Json) -> Script:
    about, draft = yield [
        ("read_opportunity", {"opportunityId": request["opportunityId"]}),
        ("generate_outreach", {k: request[k] for k in ("opportunityId", "channel", "recipientRole")}),
    ]
    service = about["service"]["name"].lower()
    return {
        "subject": draft["subject"],
        "body": draft["body"],
        "valueProposition": about["service"]["description"],
        "discoveryQuestions": [
            "Who leads this work, and when does it start?",
            f"Which part of it could use outside help with {service}?",
        ],
        "caseStudyReferences": [],
        "evidenceIds": [e["evidenceId"] for e in about["evidence"]],
        "nextAction": f"Check the text, then find the {request['recipientRole']} through a channel you may use",
    }


def _watch(request: Json, records: Json) -> Script:
    [watched] = yield [("read_watchlist", {"watchlistId": request["watchlistId"]})]
    since, until = request["since"][:10], request["until"][:10]
    changes = []
    for company in watched["companies"]:
        words = _name_words(company["domain"])
        news, jobs = yield [
            ("search_news", {"query": words, "since": since, "until": until, "limit": 10}),
            ("search_job_postings", {"domain": company["domain"], "since": since, "limit": 10}),
        ]
        found = [
            (a["title"], a["snippet"], _event_day(a["snippet"]) or a["publishedAt"], a["evidenceIds"])
            for a in _articles(news, words)
            if not DENIAL.search(a["snippet"])
        ]
        found += [
            (j["role"], f"The company is hiring: {j['role']}", j["postedOn"], [j["evidenceId"]]) for j in jobs or []
        ]
        changes += [
            {
                "companyId": company["companyId"],
                "eventKey": f"{day}|{title}"[:200],
                "description": text,
                "eventDate": day,
                "evidenceIds": evidence,
                "materiality": 60,
            }
            for title, text, day, evidence in found
            if since <= day <= until
        ]
    return {"changes": changes, "checkedCompanyIds": [c["companyId"] for c in watched["companies"]]}


def _feedback(request: Json, records: Json) -> Script:
    rows, _config = yield [
        ("read_feedback", {"campaignId": request["campaignId"], "limit": 50}),
        ("read_scoring_config", {"versionId": request["scoringConfigVersionId"]}),
    ]
    rows = [r for r in rows or [] if r["feedbackId"] in request["feedbackIds"]]
    good = sum(r["outcome"] in ("RELEVANT", "WON") for r in rows)
    findings = [f"{good} of {len(rows)} opportunities were called relevant or were won"]
    proposals = []
    enough = len(rows) >= request["minSampleSize"]
    if not enough:
        findings.append(f"At least {request['minSampleSize']} answers are needed before a change can be suggested")
    for kind in sorted({r["signalType"] for r in rows}) if enough else []:
        of_kind = [r for r in rows if r["signalType"] == kind]
        bad = [r["feedbackId"] for r in of_kind if r["outcome"] in ("NOT_RELEVANT", "LOST")]
        if len(bad) * 2 > len(of_kind) and len(of_kind) >= 5:
            word = kind.replace("_", " ").lower()
            findings.append(f"{len(bad)} of {len(of_kind)} leads from {word} events were not useful")
            proposals.append(
                {
                    "target": "ICP",
                    "description": f"Leave {word} events out of the customer profile",
                    "expectedBenefit": "Fewer leads that sales rejects",
                    "risk": "Some good leads that start with such an event would be missed",
                    "feedbackIds": bad,
                    "validationPlan": "Run the same campaign with both profiles on held-back cases and compare",
                }
            )
    return {"sampleSize": len(rows), "findings": findings, "proposals": proposals, "insufficientData": not enough}


def _compliance(request: Json, records: Json) -> Script:
    policy, _approval = yield [
        ("read_policy", {"versionId": request["policyVersionId"]}),
        ("read_approval_status", {"approvalId": request["approvalId"]}),
    ]
    failed = [c for c in records["serverChecks"] if not c["passed"]]
    if policy is None:
        advice, reasons = "REVIEW", ["The policy could not be read"]
    elif failed:
        advice, reasons = "DENY", [c["detail"] for c in failed]
    else:
        advice, reasons = "ALLOW", ["The sources may be used and no private contact details were found"]
    return {
        "recommendation": advice,
        "reasons": reasons,
        "policyReferences": [c["rule"] for c in failed or records["serverChecks"]],
        "requiredChecks": ["A person must read the text and choose a recipient they may contact"],
    }


SCRIPTS: dict[str, Callable[[Json, Json], Script]] = {
    "AG-001": _plan,
    "AG-002": _knowledge,
    "AG-003": _profile,
    "AG-004": _discovery,
    "AG-005": _research,
    "AG-006": _signals,
    "AG-007": _contacts,
    "AG-008": _matching,
    "AG-009": _scoring,
    "AG-010": _competitors,
    "AG-011": _verification,
    "AG-012": _outreach,
    "AG-013": _watch,
    "AG-014": _feedback,
    "AG-015": _compliance,
}

# --- Reading text -----------------------------------------------------------------------------------


def _name_words(domain: str) -> str:
    return domain.split(".")[0].replace("-", " ")


def _names(words: str, text: str) -> bool:
    return all(w in text.lower() for w in words.split())


def _articles(news: list[Json] | None, words: str) -> list[Json]:
    """News about the company. Copies of one article become one entry with every source."""
    merged: dict[str, Json] = {}
    for item in news or []:
        if _names(words, f"{item['title']} {item['snippet']}"):
            entry = merged.setdefault(item["snippet"], item | {"evidenceIds": []})
            entry["evidenceIds"].append(item["evidenceId"])
    return list(merged.values())


def _event_day(text: str) -> str | None:
    found = DAY.search(text)
    return str(date(int(found[3]), MONTHS.index(found[2]) + 1, int(found[1]))) if found else None


def _labelled(text: str) -> tuple[str, dict[str, list[str]]]:
    """The text before the first label, and the items after each, as in “Technologies: Java, Python”."""
    plain, *rest = LABEL.split(text)
    lists: dict[str, list[str]] = {"industries": [], "technologies": [], "problems": []}
    for label, items in zip(rest[::2], rest[1::2], strict=True):
        lists[label.split()[0].lower()] = [v.strip(" .\n") for v in items.split(",") if v.strip(" .\n")]
    return plain.strip(), lists


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in COMMON}


def _statement(text: str, evidence_ids: list[str]) -> Json:
    return {"text": text, "kind": "FACT", "evidenceIds": evidence_ids, "confidence": None}


def _signal(
    request: Json, kind: str, title: str, text: str, day: str | None, strength: int, evidence: list[str], need: str
) -> Json:
    return {
        "companyId": request["companyId"],
        "signalType": kind,
        "title": title,
        "description": text,
        "eventDate": day,
        "publishedAt": None,
        "evidenceIds": evidence,
        "strength": strength,
        "confidence": None,
        "potentialBusinessNeed": need,
    }
