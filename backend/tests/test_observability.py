"""Observability: each question is traced through its stages, with the provider that served
each one; tracing is off unless configured; ingestion jobs log structured events."""

import json
import logging

import httpx
import pytest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from echolens.config import Settings
from echolens.generation import GenerationUnavailable
from echolens.logs import JsonFormatter
from echolens.telemetry import build_tracer_provider, exporter_config
from echolens.transcription import TranscriptionError
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeGenerator, FakeQueryRewriter, FakeTranscriber

QUESTION = "Where does Qdrant keep embeddings?"


def _recording() -> tuple[TracerProvider, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


async def _ingest_talk(client: httpx.AsyncClient, run_worker: WorkerRunner) -> None:
    await client.post("/sources", files={"file": ("search-talk.mp3", b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))


def _by_name(spans: tuple[ReadableSpan, ...]) -> dict[str, ReadableSpan]:
    return {span.name: span for span in spans}


async def test_a_follow_up_question_is_traced_through_each_stage_with_its_provider(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    tracer_provider, exporter = _recording()
    async with make_client(
        settings,
        generator=FakeGenerator(provider="gemini", model="flash-lite"),
        rewriter=FakeQueryRewriter(provider="groq"),
        tracer_provider=tracer_provider,
    ) as client:
        await _ingest_talk(client, run_worker)
        history = [{"question": "What is semantic search?", "answer": "Searching by meaning."}]

        response = await client.post("/ask", json={"question": QUESTION, "history": history})

    assert response.status_code == 200
    spans = _by_name(exporter.get_finished_spans())
    assert {"ask", "rewrite", "retrieve", "generate"} <= spans.keys()
    root = spans["ask"]
    for stage in ("rewrite", "retrieve", "generate"):
        span = spans[stage]
        assert span.parent is not None and span.parent.span_id == root.context.span_id
        assert span.context.trace_id == root.context.trace_id
        assert span.end_time is not None and span.start_time is not None
        assert span.end_time >= span.start_time  # its latency
    assert spans["rewrite"].attributes is not None
    assert spans["rewrite"].attributes["echolens.provider"] == "groq"
    assert spans["generate"].attributes is not None
    assert spans["generate"].attributes["echolens.provider"] == "gemini"
    assert spans["generate"].attributes["echolens.model"] == "flash-lite"
    assert spans["retrieve"].attributes is not None
    assert spans["retrieve"].attributes["echolens.retrieved_chunks"] > 0


async def test_a_stage_whose_providers_are_all_unavailable_is_traced_as_failed(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    tracer_provider, exporter = _recording()
    unavailable = FakeGenerator(
        provider="groq", error=GenerationUnavailable("groq's rate limit was reached.")
    )
    async with make_client(
        settings, generator=unavailable, tracer_provider=tracer_provider
    ) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post("/ask", json={"question": QUESTION})

    assert response.status_code == 503
    spans = _by_name(exporter.get_finished_spans())
    assert spans["generate"].status.status_code is StatusCode.ERROR
    assert spans["ask"].status.status_code is StatusCode.ERROR


async def test_a_streamed_answer_is_traced_too(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    tracer_provider, exporter = _recording()
    async with make_client(settings, tracer_provider=tracer_provider) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post(
            "/ask", json={"question": QUESTION}, headers={"Accept": "text/event-stream"}
        )

    assert response.status_code == 200
    spans = _by_name(exporter.get_finished_spans())
    assert {"ask", "retrieve", "generate"} <= spans.keys()
    assert "rewrite" not in spans  # a first question is searched for as asked


def test_tracing_is_off_when_no_backend_is_configured() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert exporter_config(settings) is None
    assert build_tracer_provider(settings) is None


def test_langfuse_keys_send_traces_to_langfuse_cloud() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        langfuse_public_key="pk-lf-1",
        langfuse_secret_key="sk-lf-2",
    )

    assert exporter_config(settings) == (
        "https://cloud.langfuse.com/api/public/otel/v1/traces",
        {"Authorization": "Basic cGstbGYtMTpzay1sZi0y"},  # base64 of "pk-lf-1:sk-lf-2"
    )


def test_any_otlp_backend_can_be_configured_with_its_endpoint_and_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHOLENS_TRACING_ENDPOINT", "http://collector:4318/v1/traces")
    monkeypatch.setenv("ECHOLENS_TRACING_HEADERS", "Authorization=Bearer abc, X-Team=echo")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert exporter_config(settings) == (
        "http://collector:4318/v1/traces",
        {"Authorization": "Bearer abc", "X-Team": "echo"},
    )
    assert build_tracer_provider(settings) is not None


def _ingestion_events(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", "").startswith("ingestion.")]


async def test_an_ingestion_job_logs_structured_events_through_to_ready(
    client: httpx.AsyncClient, run_worker: WorkerRunner, caplog: pytest.LogCaptureFixture
) -> None:
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()
    caplog.set_level(logging.INFO, logger="echolens")

    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))

    events = _ingestion_events(caplog)
    assert [(e.event, getattr(e, "stage", None)) for e in events] == [  # type: ignore[attr-defined]
        ("ingestion.started", "transcribing"),
        ("ingestion.stage", "indexing"),
        ("ingestion.ready", None),
    ]
    for event in events:
        assert event.job_id == started["job"]["id"]  # type: ignore[attr-defined]
        assert event.source_id == started["source"]["id"]  # type: ignore[attr-defined]
    ready = events[-1]
    assert ready.segments == len(SEARCH_TALK.segments)  # type: ignore[attr-defined]
    assert ready.chunks > 0  # type: ignore[attr-defined]
    assert ready.duration_seconds >= 0  # type: ignore[attr-defined]


async def test_a_failed_ingestion_job_logs_its_stage_and_error(
    client: httpx.AsyncClient, run_worker: WorkerRunner, caplog: pytest.LogCaptureFixture
) -> None:
    await client.post("/sources", files={"file": ("broken.mp3", b"ID3", "audio/mpeg")})
    caplog.set_level(logging.INFO, logger="echolens")

    await run_worker(FakeTranscriber(error=TranscriptionError("The audio could not be decoded.")))

    failed = _ingestion_events(caplog)[-1]
    assert failed.event == "ingestion.failed"  # type: ignore[attr-defined]
    assert failed.levelno == logging.ERROR
    assert failed.stage == "transcribing"  # type: ignore[attr-defined]
    assert failed.error == "The audio could not be decoded."  # type: ignore[attr-defined]


def test_json_logs_put_each_event_and_its_fields_on_one_line() -> None:
    record = logging.LogRecord(
        "echolens.ingestion", logging.ERROR, __file__, 1, "ingestion failed", None, None
    )
    record.event = "ingestion.failed"
    record.stage = "transcribing"
    record.error = "The audio could not be decoded."

    line = JsonFormatter().format(record)

    assert "\n" not in line
    parsed = json.loads(line)
    assert parsed["level"] == "ERROR"
    assert parsed["logger"] == "echolens.ingestion"
    assert parsed["message"] == "ingestion failed"
    assert parsed["event"] == "ingestion.failed"
    assert parsed["stage"] == "transcribing"
    assert parsed["error"] == "The audio could not be decoded."
    assert "time" in parsed
