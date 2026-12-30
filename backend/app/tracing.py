"""Traces with OpenTelemetry: how long each request, run, agent, model call and tool call took. Off without an address.

A run's trace has the run's own ID, so a slow run is found by the ID in its web address. Spans carry names, codes and
counts. They never carry prompts, answers, tool arguments, addresses, error texts or keys: whoever reads the traces may
not be allowed to read those.

The provider is our own and not the global one. Google ADK writes its own spans to the global one, with more in them.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanProcessor
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import NonRecordingSpan, Span, SpanContext, StatusCode, TraceFlags

from app.config import Settings

Value = str | int | float | bool
_wanted: ContextVar[tuple[uuid.UUID, uuid.UUID | None] | None] = ContextVar("wanted", default=None)
_tracer: trace.Tracer = trace.NoOpTracer()


class _Ids(RandomIdGenerator):
    """IDs from our own records, so a span's parent is known in any thread without handing a context around."""

    def generate_trace_id(self) -> int:
        wanted = _wanted.get()
        return wanted[0].int if wanted else super().generate_trace_id()

    def generate_span_id(self) -> int:
        wanted = _wanted.get()
        return _short(wanted[1]) if wanted and wanted[1] else super().generate_span_id()


def _short(value: uuid.UUID) -> int:
    return value.int >> 64


def start(settings: Settings, service: str, processor: SpanProcessor | None = None) -> None:
    """Called once when the API or the worker starts. `processor` is given by tests."""
    global _tracer
    if processor is None:
        if not settings.traces_endpoint:
            return
        headers = settings.traces_headers.get_secret_value() if settings.traces_headers else ""
        pairs = (h.partition("=") for h in headers.split(",") if "=" in h)
        exporter = OTLPSpanExporter(
            endpoint=f"{settings.traces_endpoint.rstrip('/')}/v1/traces",
            headers={name.strip(): value.strip() for name, _, value in pairs},
        )
        processor = BatchSpanProcessor(exporter)
    provider = TracerProvider(resource=Resource.create({"service.name": f"onduai-{service}"}), id_generator=_Ids())
    provider.add_span_processor(processor)
    _tracer = provider.get_tracer("onduai")


def begin(
    name: str,
    trace_id: uuid.UUID,
    own: uuid.UUID | None = None,
    parent: uuid.UUID | None = None,
    **attributes: Value | None,
) -> Span:
    """The caller ends it. `own` gives the span an ID that a later `parent` can name."""
    context = Context()
    if parent:
        above = SpanContext(trace_id.int, _short(parent), is_remote=True, trace_flags=TraceFlags(TraceFlags.SAMPLED))
        context = trace.set_span_in_context(NonRecordingSpan(above), context)
    token = _wanted.set((trace_id, own))
    try:
        given = {f"onduai.{key}" if "." not in key else key: v for key, v in attributes.items() if v is not None}
        return _tracer.start_span(name, context, attributes=given)
    finally:
        _wanted.reset(token)


def fail(span: Span, code: str) -> None:
    span.set_attribute("error.type", code)
    span.set_status(StatusCode.ERROR)


@contextmanager
def span(
    name: str,
    trace_id: uuid.UUID,
    own: uuid.UUID | None = None,
    parent: uuid.UUID | None = None,
    **attributes: Value | None,
) -> Iterator[Span]:
    current = begin(name, trace_id, own, parent, **attributes)
    try:
        yield current
    except BaseException as exc:
        fail(current, type(exc).__name__)  # the type only: the text of an error may hold data
        raise
    finally:
        current.end()
