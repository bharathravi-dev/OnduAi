"""Traces: one run is one trace with the run's own ID, and nothing in it tells what was read or written."""

import uuid

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import tracing


@pytest.fixture
def spans(settings, monkeypatch):
    monkeypatch.setattr(tracing, "_tracer", tracing._tracer)  # put back after the test
    exporter = InMemorySpanExporter()
    tracing.start(settings, "test", SimpleSpanProcessor(exporter))
    return exporter


def test_without_an_address_nothing_is_traced(settings, monkeypatch):
    monkeypatch.setattr(tracing, "_tracer", trace.NoOpTracer())
    tracing.start(settings, "test")
    with tracing.span("x", uuid.uuid4()) as span:
        assert not span.is_recording()


def test_a_run_is_one_trace_without_any_content(spans, opportunity):
    found = opportunity()
    run = uuid.UUID(found["run"])
    mine = [s for s in spans.get_finished_spans() if s.context.trace_id == run.int]
    by_id = {s.context.span_id: s for s in mine}
    assert len(by_id) == len(mine)
    top = [s for s in mine if s.parent is None]
    assert [s.name for s in top] == ["run CAMPAIGN"]
    agents = [s for s in mine if s.name.startswith("agent ")]
    assert {"agent AG-004", "agent AG-011"} <= {s.name for s in agents}
    assert all(by_id[s.parent.span_id] is top[0] for s in agents)
    below = [s for s in mine if s.name.startswith("tool ") or s.name == "model"]
    assert {s.name for s in below} >= {"model", "tool search_companies"}
    assert all(by_id[s.parent.span_id] in agents for s in below)
    model = next(s for s in below if s.name == "model")
    assert "gen_ai.usage.output_tokens" in model.attributes

    keys = {k for s in mine for k in s.attributes}
    assert keys <= {
        "onduai.provider", "onduai.agent", "onduai.task", "onduai.mode", "onduai.tool_calls", "error.type",
        "gen_ai.provider.name", "gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    }  # fmt: skip
    text = " ".join(s.to_json() for s in spans.get_finished_spans())
    for private in ("Example Retail", "example-retail", "http://", "https://", "Find companies that need"):
        assert private not in text
    assert not any(s.events for s in spans.get_finished_spans())  # an exception event would hold its text


def test_a_request_is_named_by_its_pattern(spans, client, sign_in):
    headers = sign_in("SALES")
    missing = uuid.uuid4()
    reply = client.get(f"/api/v1/opportunities/{missing}?q=private-word", headers=headers)
    client.get("/health/live")
    names = [s.name for s in spans.get_finished_spans()]
    assert names == ["POST /api/v1/auth/demo", "GET /api/v1/opportunities/<uuid:opportunity_id>"]
    last = spans.get_finished_spans()[-1]
    assert f"{last.context.trace_id:032x}" == reply.headers["X-Trace-Id"]
    assert last.attributes["http.response.status_code"] == 404
    assert str(missing) not in last.to_json() and "private-word" not in last.to_json()


def test_the_text_of_an_error_stays_out(spans):
    with pytest.raises(ValueError), tracing.span("x", uuid.uuid4()):
        raise ValueError("secret-value")
    (span,) = spans.get_finished_spans()
    assert span.attributes["error.type"] == "ValueError" and "secret-value" not in span.to_json()
