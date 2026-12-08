import asyncio
from collections.abc import AsyncIterator, Awaitable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Protocol

import asyncpg
import httpx
import pytest
from opentelemetry.trace import NoOpTracerProvider, TracerProvider
from qdrant_client import AsyncQdrantClient

from echolens import db
from echolens.api import create_app
from echolens.config import Settings
from echolens.embedding import Embedder
from echolens.generation import AnswerGenerator
from echolens.readiness import check_dependencies
from echolens.reranking import Reranker
from echolens.rewriting import QueryRewriter
from echolens.speakers import SpeakerExtractor
from echolens.transcription import Transcriber
from echolens.worker import build_worker
from echolens.youtube import YouTubeResolver
from tests.fakes import (
    FakeEmbedder,
    FakeGenerator,
    FakeQueryRewriter,
    FakeSpeakerExtractor,
    FakeYouTubeResolver,
)


class ClientFactory(Protocol):
    def __call__(
        self,
        settings: Settings,
        *,
        embedder: Embedder | None = None,
        generator: AnswerGenerator | None = None,
        generators: Sequence[AnswerGenerator] | None = None,
        youtube: YouTubeResolver | None = None,
        rewriter: QueryRewriter | None = None,
        rewriters: Sequence[QueryRewriter] | None = None,
        reranker: Reranker | None = None,
        tracer_provider: TracerProvider | None = None,
    ) -> AbstractAsyncContextManager[httpx.AsyncClient]: ...


TEST_DATABASE = "echolens_test"
TEST_REDIS_DB = 15


def _with_database(url: str, database: str) -> str:
    base, _, _ = url.rpartition("/")
    return f"{base}/{database}"


@pytest.fixture(scope="session", autouse=True)
def _services_are_running() -> None:
    """Fail fast with a clear message when the real services the API tests need are down."""
    checks = asyncio.run(check_dependencies(Settings()))
    down = [name for name, result in checks.items() if result != "ok"]
    if down:
        pytest.exit(
            f"Services not reachable: {', '.join(down)}. "
            "Start them with `docker compose up -d postgres qdrant redis`.",
            returncode=1,
        )


@pytest.fixture(scope="session")
def _test_database(_services_are_running: None) -> str:
    """A dedicated database for tests, so they never touch development data."""
    admin_url = Settings().database_url

    async def ensure() -> None:
        conn = await asyncpg.connect(admin_url)
        try:
            exists = await conn.fetchval(
                "SELECT 1 FROM pg_database WHERE datname = $1", TEST_DATABASE
            )
            if not exists:
                await conn.execute(f'CREATE DATABASE "{TEST_DATABASE}"')
        finally:
            await conn.close()

    asyncio.run(ensure())
    return _with_database(admin_url, TEST_DATABASE)


async def _truncate_tables(database_url: str) -> None:
    conn = await asyncpg.connect(database_url)
    try:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename <> 'schema_migrations'"
        )
        if tables:
            names = ", ".join(f'"{t["tablename"]}"' for t in tables)
            await conn.execute(f"TRUNCATE {names} CASCADE")
    finally:
        await conn.close()


@pytest.fixture
async def settings(_test_database: str, tmp_path: Path) -> AsyncIterator[Settings]:
    """Settings for the real services, isolated from development data: own database,
    Redis database, queue and media directory."""
    redis_base, _, _ = Settings().redis_url.rpartition("/")
    settings = Settings(
        database_url=_test_database,
        redis_url=f"{redis_base}/{TEST_REDIS_DB}",
        data_dir=tmp_path / "data",
        queue_name=f"echolens-test-{tmp_path.name}",
        qdrant_collection=f"echolens-test-{tmp_path.name}",
        # The fake embedder's word-overlap scores run lower than bge-m3's cosine scores.
        ask_min_score=0.1,
        reranker="none",  # tests that rerank pass a fake reranker
    )
    await _truncate_tables(settings.database_url)  # a crashed earlier run may have left rows
    yield settings
    await _truncate_tables(settings.database_url)
    qdrant = AsyncQdrantClient(url=settings.qdrant_url)
    try:
        if await qdrant.collection_exists(settings.qdrant_collection):
            await qdrant.delete_collection(settings.qdrant_collection)
    finally:
        await qdrant.close()


@pytest.fixture
def make_client() -> ClientFactory:
    """Build an in-process HTTP client for an app created with the given settings. A single
    `generator` or `rewriter` is a chain of one."""

    @asynccontextmanager
    async def _make(
        settings: Settings,
        *,
        embedder: Embedder | None = None,
        generator: AnswerGenerator | None = None,
        generators: Sequence[AnswerGenerator] | None = None,
        youtube: YouTubeResolver | None = None,
        rewriter: QueryRewriter | None = None,
        rewriters: Sequence[QueryRewriter] | None = None,
        reranker: Reranker | None = None,
        tracer_provider: TracerProvider | None = None,
    ) -> AsyncIterator[httpx.AsyncClient]:
        app = create_app(
            settings,
            embedder=embedder or FakeEmbedder(),
            generators=generators or [generator or FakeGenerator()],
            youtube=youtube or FakeYouTubeResolver(),
            rewriters=rewriters or [rewriter or FakeQueryRewriter()],
            reranker=reranker,  # None: no reranking, as the test settings say
            # Never the configured backend: tests stay offline whatever `.env` says.
            tracer_provider=tracer_provider or NoOpTracerProvider(),
        )
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            yield client

    return _make


@pytest.fixture
async def client(
    settings: Settings, make_client: ClientFactory
) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(settings) as c:
        yield c


def _chain[P](providers: P | Sequence[P]) -> list[P]:
    return list(providers) if isinstance(providers, Sequence) else [providers]


class WorkerRunner(Protocol):
    def __call__(
        self,
        transcriber: Transcriber | Sequence[Transcriber],
        *,
        embedder: Embedder | None = None,
        youtube: YouTubeResolver | None = None,
        speaker_extractor: SpeakerExtractor | Sequence[SpeakerExtractor] | None = None,
        settings: Settings = ...,
    ) -> Awaitable[None]: ...


@pytest.fixture
def run_worker(settings: Settings) -> WorkerRunner:
    """Run the ingestion worker until the queue is empty (arq burst mode), with the test
    settings or variations of them. A single transcriber or speaker extractor is a chain of
    one."""

    async def _run(
        transcriber: Transcriber | Sequence[Transcriber],
        *,
        embedder: Embedder | None = None,
        youtube: YouTubeResolver | None = None,
        speaker_extractor: SpeakerExtractor | Sequence[SpeakerExtractor] | None = None,
        settings: Settings = settings,
    ) -> None:
        pool = await db.create_pool(settings.database_url)
        worker = build_worker(
            settings,
            context={
                "pool": pool,
                "transcribers": _chain(transcriber),
                "embedder": embedder or FakeEmbedder(),
                "youtube": youtube or FakeYouTubeResolver(),
                "speaker_extractors": _chain(speaker_extractor or FakeSpeakerExtractor()),
            },
            burst=True,
        )
        try:
            await worker.main()
        finally:
            # Not `worker.close()`: it sends SIGUSR1, which Windows doesn't have.
            await worker.pool.aclose()
            await pool.close()

    return _run
