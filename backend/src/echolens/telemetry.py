"""Tracing: OpenTelemetry spans for each stage of answering a question, exported over OTLP to
Langfuse Cloud or any other backend. Off unless configured: spans then cost nothing."""

import base64
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode, Tracer

from echolens.config import Settings
from echolens.providers import ServedBy

TRACER_NAME = "echolens"


def exporter_config(settings: Settings) -> tuple[str, dict[str, str]] | None:
    """Where traces go and the headers to send with them: the OTLP/HTTP traces endpoint
    when one is set, else Langfuse's when its keys are; None turns tracing off."""
    if settings.tracing_endpoint:
        return settings.tracing_endpoint, dict(settings.tracing_headers)
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        credentials = f"{settings.langfuse_public_key}:{settings.langfuse_secret_key}"
        token = base64.b64encode(credentials.encode()).decode()
        endpoint = f"{settings.langfuse_host.rstrip('/')}/api/public/otel/v1/traces"
        return endpoint, {"Authorization": f"Basic {token}"}
    return None


def build_tracer_provider(settings: Settings) -> TracerProvider | None:
    """A tracer provider exporting to the configured backend; None when none is."""
    config = exporter_config(settings)
    if config is None:
        return None
    # Imported here so a test run without tracing never loads the exporter.
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    endpoint, headers = config
    provider = TracerProvider(resource=Resource.create({"service.name": TRACER_NAME}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, headers=headers))
    )
    return provider


def tracer(provider: trace.TracerProvider | None) -> Tracer:
    """The tracer for EchoLens's spans; a no-op one when tracing is off."""
    return (provider or trace.NoOpTracerProvider()).get_tracer(TRACER_NAME)


@contextmanager
def stage(tracer: Tracer, name: str, parent: Span | None = None) -> Iterator[Span]:
    """A span for one stage, a child of `parent`. It is never made the current span, so it
    is safe to hold across the yields of an async generator. An error, cancellation included,
    ends it as failed; a client that stopped reading (GeneratorExit) does not."""
    context = trace.set_span_in_context(parent) if parent is not None else None
    span = tracer.start_span(name, context=context)
    try:
        yield span
    except BaseException as exc:
        if not isinstance(exc, GeneratorExit):  # a client that stopped reading
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
        raise
    finally:
        span.end()


def record_served_by(span: Span, served_by: ServedBy) -> None:
    """Name the provider and model that served a stage: as EchoLens's own attributes, and
    as OpenTelemetry's GenAI ones, which Langfuse shows as the model."""
    span.set_attribute("gen_ai.system", served_by.provider)
    span.set_attribute("gen_ai.request.model", served_by.model)
    span.set_attribute("echolens.provider", served_by.provider)
    span.set_attribute("echolens.model", served_by.model)
