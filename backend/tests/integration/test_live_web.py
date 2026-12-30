"""The live internet source, with a stand-in for Anthropic's servers. No test here reaches the internet."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta

import anthropic
import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import tables as t
from app.schemas.contracts import RunMode
from app.seed import fixed_id, seed_live
from app.tools.gateway import Gateway
from app.tools.web import ClaudeWeb, owns_site, readable
from tests.integration.conftest import APP

ORG = fixed_id("live:org")
LINES = """Here are the results.
COMPANY_SITE | Acme Retail Ltd | http://www.acme-retail.example/about?utm_source=x | Acme sells shop software in India.
NEWS | Acme Retail Ltd | https://news.example/acme-cloud | Acme will move to the cloud.
COMPANY_SITE | Globex | https://www.linkedin.com/company/globex | A company page.
COMPANY_SITE | Initech | https://made-up.example/ | The model invented this address."""


def result(url, title, age=None):
    return {"type": "web_search_result", "url": url, "title": title, "page_age": age, "encrypted_content": "x"}


FOUND = [
    result("http://www.acme-retail.example/about?utm_source=x", "About Acme Retail"),
    result("https://news.example/acme-cloud", "Acme moves to the cloud", "December 15, 2026"),
    result("https://www.linkedin.com/company/globex", "Globex | LinkedIn"),
]


def reply(content, stop="end_turn", tokens=(1000, 100)):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
    }


def searched(text=LINES, found=FOUND):
    quote = {
        "type": "web_search_result_location",
        "url": "https://news.example/acme-cloud",
        "title": "Acme moves to the cloud",
        "encrypted_index": "x",
        "cited_text": "Acme Retail said it will move its shop platform to the cloud in 2027.",
    }
    return [
        {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "q"}},
        {"type": "web_search_tool_result", "tool_use_id": "s1", "content": found},
        {"type": "text", "text": text, "citations": [quote]},
    ]


def fetched(
    url="https://acme-retail.example/about", data="Menu\nHome\nAcme Retail builds software for shops in India."
):
    document = {
        "type": "document",
        "source": {"type": "text", "media_type": "text/plain", "data": data},
        "title": "About",
    }
    content = {"type": "web_fetch_result", "url": url, "content": document, "retrieved_at": "2026-12-29T10:00:00Z"}
    return [{"type": "web_fetch_tool_result", "tool_use_id": "f1", "content": content}]


@pytest.fixture
def web(owner_engine, engine, make_task):
    with Session(owner_engine) as session, session.begin():
        seed_live(session)
    settings = Settings(
        database_url=APP,
        fixture_auth_secret="t" * 40,
        data_mode="live",
        live_data_enabled=True,
        local_live_sign_in=True,
        model_provider="claude",
        model_id="claude-opus-5-6",
        model_input_usd_per_million=4,
        model_output_usd_per_million=20,
        max_run_cost_usd=1,
    )

    class Web:
        answers: list = []
        asked: list = []

        def __init__(self):
            self.answers, self.asked = [], []
            client = anthropic.Anthropic(
                api_key="test", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(self.answer))
            )
            self.gateway = Gateway(engine, settings, [ClaudeWeb(engine, settings, client)], lambda host: ["10.0.0.1"])
            made = make_task("AG-004", org="live:org", user="live:user:admin", mode="LIVE")
            limits = made.constraints.model_copy(update={"max_tokens": 500_000, "max_cost_usd": 1.0})
            self.ctx = made.__class__(**(made.__dict__ | {"mode": RunMode.LIVE, "constraints": limits}))

        def answer(self, request):
            self.asked.append(json.loads(request.content))
            status, body = self.answers.pop(0)
            return httpx.Response(status, json=body)

        def call(self, tool, args, *answers):
            self.answers += [a if isinstance(a, tuple) else (200, a) for a in answers]
            return self.gateway.call(self.ctx, tool, args)

        def run(self):
            with Session(owner_engine) as session:
                session.connection().exec_driver_sql(f"SELECT set_config('app.organisation_id', '{ORG}', false)")
                return session.get_one(t.AgentExecution, self.ctx.execution_id)

    yield Web()
    with Session(owner_engine) as session, session.begin():
        session.connection().exec_driver_sql(f"SELECT set_config('app.organisation_id', '{ORG}', true)")
        session.execute(delete(t.Evidence).where(t.Evidence.organisation_id == ORG))


def test_a_search_keeps_only_real_addresses_and_exact_quotes(web, owner_engine):
    out = web.call("web_search", {"query": "retail companies India", "limit": 5}, reply(searched()))
    assert out.ok, out.error
    shown = [(i["kind"], i["url"]) for i in out.data]
    assert shown == [
        ("COMPANY_SITE", "https://www.acme-retail.example/about"),
        ("NEWS", "https://news.example/acme-cloud"),
        ("WEB_PAGE", "https://www.linkedin.com/company/globex"),  # a listing is not the company's own site
    ]
    assert "retail companies India" in web.asked[0]["messages"][0]["content"]
    assert web.asked[0]["tools"][0]["max_uses"] == 1
    with Session(owner_engine) as session:
        session.connection().exec_driver_sql(f"SELECT set_config('app.organisation_id', '{ORG}', false)")
        rows = {e.source_type: e for e in session.scalars(select(t.Evidence).where(t.Evidence.organisation_id == ORG))}
    assert rows["COMPANY_SITE"].publisher == "acme-retail.example"
    assert rows["COMPANY_SITE"].excerpt == "About Acme Retail"  # not the model's own sentence
    assert rows["NEWS"].excerpt.startswith("Acme Retail said")
    assert rows["NEWS"].published_at == datetime(2026, 12, 15, tzinfo=UTC)


def test_the_cost_of_a_search_counts_in_the_run(web):
    web.call("web_search", {"query": "x"}, reply(searched()))
    run = web.run()
    assert run.tokens_used == 1100
    assert float(run.cost_used_usd) == pytest.approx(0.01 + 1000 * 4e-6 + 100 * 20e-6)
    refused = web.call("web_search", {"query": "x"}, (429, {"type": "error", "error": {"type": "rate_limit_error"}}))
    assert refused.error.code == "RATE_LIMIT" and web.run().tokens_used == 1100


def test_a_search_stops_at_the_budget(web):
    poor = web.ctx.constraints.model_copy(update={"max_cost_usd": 0.05})
    web.ctx = web.ctx.__class__(**(web.ctx.__dict__ | {"constraints": poor}))
    assert web.call("web_search", {"query": "x"}).error.code == "BUDGET_EXCEEDED" and web.asked == []


def test_only_a_site_that_a_search_found_can_be_read(web):
    page = {"url": "https://acme-retail.example/about"}
    assert web.call("fetch_webpage", page).error.code == "POLICY_DENIED" and web.asked == []
    web.call("web_search", {"query": "x"}, reply(searched()))
    read = web.call("fetch_webpage", page, reply(fetched()))
    assert read.ok, read.error
    assert read.data["excerpt"] == "Acme Retail builds software for shops in India."
    moved = web.call("fetch_webpage", page, reply(fetched("https://elsewhere.example/")))
    assert moved.error.code == "POLICY_DENIED"
    empty = {
        "type": "web_fetch_tool_result",
        "tool_use_id": "f",
        "content": {"type": "web_fetch_tool_result_error", "error_code": "url_not_allowed"},
    }
    assert "url_not_allowed" in web.call("fetch_webpage", page, reply([empty])).error.message


def test_a_paused_answer_is_continued_and_errors_are_plain(web):
    first, *rest = searched()
    out = web.call("web_search", {"query": "x"}, reply([first], "pause_turn"), reply(rest))
    assert len(out.data) == 3 and web.asked[1]["messages"][-1]["role"] == "assistant"
    failed = [
        first,
        {
            "type": "web_search_tool_result",
            "tool_use_id": "s1",
            "content": {"type": "web_search_tool_result_error", "error_code": "unavailable"},
        },
    ]
    assert "unavailable" in web.call("web_search", {"query": "x"}, reply(failed)).error.message
    denied = (401, {"type": "error", "error": {"type": "authentication_error", "message": "bad"}})
    assert web.call("web_search", {"query": "x"}, denied).error.code == "AUTH_REQUIRED"


def test_old_news_is_left_out(web, make_task):
    until = date(2026, 12, 29)
    news = make_task("AG-005", org="live:org", user="live:user:admin", mode="LIVE")
    web.ctx = news.__class__(
        **(
            news.__dict__
            | {
                "mode": RunMode.LIVE,
                "constraints": web.ctx.constraints.model_copy(update={"allowed_tools": ["search_news"]}),
            }
        )
    )

    def ask(since):
        args = {"query": "Acme", "since": since.isoformat(), "until": until.isoformat()}
        out = web.call("search_news", args, reply(searched()))
        return [i["url"] for i in out.data]

    assert "https://news.example/acme-cloud" in ask(until - timedelta(days=30))
    assert "https://news.example/acme-cloud" not in ask(until - timedelta(days=5))


@pytest.mark.parametrize(
    ("name", "site", "own"),
    [
        ("Tata Consultancy Services", "tcs.com", True),
        ("Acme Retail Ltd", "careers.acmeretail.example", True),
        ("3M Company", "3m.com", True),
        ("The Global Bank", "bankingnews.example", False),
        ("Acme", "linkedin.com", False),
        ("Ltd", "example.com", False),
    ],
)
def test_a_site_must_carry_the_name_of_its_company(name, site, own):
    assert owns_site(name, site) is own


def test_menus_are_left_out_of_a_page():
    assert readable("Home\nProducts\n\nWe build   shops.\nContact") == "We build shops."
    assert readable("Home\nProducts") == "Home\nProducts"


def test_the_local_live_sign_in_has_its_own_empty_organisation(owner_engine):
    with Session(owner_engine) as session, session.begin():
        assert seed_live(session) == ORG != fixed_id("org")
        session.connection().exec_driver_sql(f"SELECT set_config('app.organisation_id', '{ORG}', true)")
        assert session.scalars(
            select(t.User.oidc_subject).where(t.User.organisation_id == ORG).order_by(t.User.oidc_subject)
        ).all() == [
            "local-live|admin",
            "local-live|sales",
            "local-live|viewer",
        ]
        assert session.scalars(
            select(t.Capability).where(t.Capability.organisation_id == ORG)
        ).all() == [] and uuid.UUID(str(ORG))
