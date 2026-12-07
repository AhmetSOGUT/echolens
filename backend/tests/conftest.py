import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import asyncpg
import httpx
import pytest

from echolens import db
from echolens.api import create_app
from echolens.config import Settings
from echolens.readiness import check_dependencies
from echolens.transcription import Transcriber, Transcript, TranscriptSegment
from echolens.worker import build_worker

ClientFactory = Callable[[Settings], AbstractAsyncContextManager[httpx.AsyncClient]]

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
    )
    await _truncate_tables(settings.database_url)  # a crashed earlier run may have left rows
    yield settings
    await _truncate_tables(settings.database_url)


@pytest.fixture
def make_client() -> ClientFactory:
    """Build an in-process HTTP client for an app created with the given settings."""

    @asynccontextmanager
    async def _make(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
        app = create_app(settings)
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


class FakeTranscriber:
    """Deterministic stand-in for Whisper: returns a fixed Transcript, or raises a given error."""

    def __init__(
        self, transcript: Transcript | None = None, error: Exception | None = None
    ) -> None:
        self.transcript = transcript or Transcript(
            language="en",
            segments=[
                TranscriptSegment(0.0, 4.2, "Welcome to the show."),
                TranscriptSegment(4.2, 9.8, "Today we talk about retrieval augmented generation."),
            ],
        )
        self.error = error
        self.calls: list[Path] = []

    async def transcribe(self, media_path: Path) -> Transcript:
        self.calls.append(media_path)
        if self.error:
            raise self.error
        return self.transcript


WorkerRunner = Callable[[Transcriber], Awaitable[None]]


@pytest.fixture
def run_worker(settings: Settings) -> WorkerRunner:
    """Run the ingestion worker until the queue is empty (arq burst mode)."""

    async def _run(transcriber: Transcriber) -> None:
        pool = await db.create_pool(settings.database_url)
        worker = build_worker(
            settings, context={"pool": pool, "transcriber": transcriber}, burst=True
        )
        try:
            await worker.main()
        finally:
            # Not `worker.close()`: it sends SIGUSR1, which Windows doesn't have.
            await worker.pool.aclose()
            await pool.close()

    return _run
