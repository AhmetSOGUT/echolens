"""The backend for the Playwright end-to-end test: the real API and ingestion worker on the
real services, with fake providers (YouTube, transcription, embeddings, LLM).

Run with `uv run uvicorn tests.e2e_server:create_e2e_app --factory --port 8100`.
It starts from an empty archive in its own database, Redis database, queue and collection.
"""

import asyncio
import contextlib
import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import asyncpg
from fastapi import FastAPI
from qdrant_client import AsyncQdrantClient

from echolens import db
from echolens.api import create_app
from echolens.config import Settings
from echolens.transcription import Transcript, TranscriptSegment
from echolens.worker import build_worker
from echolens.youtube import DownloadedAudio, Playlist, VideoCheck, VideoUnavailable
from tests.fakes import (
    SEARCH_TALK,
    FakeEmbedder,
    FakeGenerator,
    FakeQueryRewriter,
    FakeSpeakerExtractor,
    FakeTranscriber,
    FakeYouTubeResolver,
)

# A playlist of two talks; the second one's first download fails, so it can be retried.
PLAYLIST_ID = "PLe2eSearchTalks"
FLAKY_VIDEO_ID = "e2eFlaky002"
PLAYLIST = Playlist(title="Search talks", video_ids=["e2eSteady01", FLAKY_VIDEO_ID])
# A video the Collections test adds into a Collection: the search talk under its own title.
COLLECTED_VIDEO_ID = "e2eCollect1"
# A video the conversation test asks about: a talk about bees, under its own title.
CONVERSATION_VIDEO_ID = "e2eConvo001"
# Two videos the Source-scope test picks one of: both a bread talk, under their own titles.
SCOPE_VIDEO_IDS = ("e2eScopeA01", "e2eScopeB01")
# A video the design test looks at every screen with: a gardening talk under its own title.
DESIGN_VIDEO_ID = "e2eDesign01"
# A video the demo test checks the attribution of: a gardening talk under its own title.
DEMO_VIDEO_ID = "e2eDemo0001"
TITLES = {
    "e2eSteady01": "Steady talk",
    FLAKY_VIDEO_ID: "Flaky talk",
    COLLECTED_VIDEO_ID: "Collected talk",
    CONVERSATION_VIDEO_ID: "Conversation recording",
    DESIGN_VIDEO_ID: "Design talk",
    DEMO_VIDEO_ID: "Demo talk",
    SCOPE_VIDEO_IDS[0]: "Scope talk A",
    SCOPE_VIDEO_IDS[1]: "Scope talk B",
}
# The playlist's talks are about something else, so they never tie with the search talk
# in another test's answer.
GARDENING_TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(0.0, 15.0, "Tomatoes need plenty of sun."),
        TranscriptSegment(15.0, 30.0, "Water them early in the morning."),
    ],
)
# About something no other test asks, so their answers never cite it.
BREAD_TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(0.0, 15.0, "Sourdough rises slowly because wild yeast is patient."),
        TranscriptSegment(15.0, 30.0, "Bake the loaf in a hot covered pot."),
    ],
)
BEES_TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(0.0, 15.0, "Bees dance to point the hive at flowers."),
        TranscriptSegment(15.0, 30.0, "Honey never spoils."),
    ],
)

E2E_DATABASE = "echolens_e2e"
E2E_REDIS_DB = 14
WORKER_POLL_SECONDS = 0.5


class E2EYouTubeResolver(FakeYouTubeResolver):
    """The fake YouTube, whose flaky video can't be downloaded the first time."""

    def __init__(self) -> None:
        super().__init__(playlists={PLAYLIST_ID: PLAYLIST}, titles=TITLES)
        self.flaky_failed = False

    async def download_audio(
        self, video_id: str, destination: Path, *, check: VideoCheck | None = None
    ) -> DownloadedAudio:
        if video_id == FLAKY_VIDEO_ID and not self.flaky_failed:
            self.flaky_failed = True
            raise VideoUnavailable("The download timed out.")
        audio = await super().download_audio(video_id, destination, check=check)
        # The audio names its video, so the transcriber knows which talk it is.
        audio.path.write_text(video_id)
        return audio


class E2ETranscriber(FakeTranscriber):
    """The fake Whisper: the playlist's talks and the design and demo tests' are about
    gardening, the conversation test's about bees, the Source-scope test's about bread, any
    other video is the search talk."""

    def __init__(self) -> None:
        super().__init__(transcript=SEARCH_TALK)

    async def transcribe(self, media_path: Path) -> Transcript:
        transcript = await super().transcribe(media_path)
        video_id = await anyio.Path(media_path).read_text()
        if video_id in PLAYLIST.video_ids or video_id in (DESIGN_VIDEO_ID, DEMO_VIDEO_ID):
            return GARDENING_TALK
        if video_id == CONVERSATION_VIDEO_ID:
            return BEES_TALK
        if video_id in SCOPE_VIDEO_IDS:
            return BREAD_TALK
        return transcript


def _e2e_settings() -> Settings:
    defaults = Settings()
    database_base, _, _ = defaults.database_url.rpartition("/")
    redis_base, _, _ = defaults.redis_url.rpartition("/")
    return Settings(
        database_url=f"{database_base}/{E2E_DATABASE}",
        redis_url=f"{redis_base}/{E2E_REDIS_DB}",
        data_dir=Path(tempfile.mkdtemp(prefix="echolens-e2e-")),
        queue_name="echolens-e2e",
        qdrant_collection="echolens-e2e",
        cors_origins=[os.environ.get("ECHOLENS_E2E_WEB_ORIGIN", "http://localhost:3100")],
        ask_min_score=0.1,  # the fake embedder's scores run lower than bge-m3's
        reranker="none",
    )


async def _reset(settings: Settings, admin_url: str) -> None:
    """Create the e2e database if needed and empty every store."""
    conn = await asyncpg.connect(admin_url)
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", E2E_DATABASE):
            await conn.execute(f'CREATE DATABASE "{E2E_DATABASE}"')
    finally:
        await conn.close()

    pool = await db.create_pool(settings.database_url)  # also migrates
    try:
        await pool.execute("TRUNCATE sources, collections, conversations CASCADE")
    finally:
        await pool.close()

    qdrant = AsyncQdrantClient(url=settings.qdrant_url)
    try:
        if await qdrant.collection_exists(settings.qdrant_collection):
            await qdrant.delete_collection(settings.qdrant_collection)
    finally:
        await qdrant.close()


async def _run_worker(settings: Settings) -> None:
    """Drain the queue every half second. Burst runs avoid arq's signal handling, which
    Windows lacks."""
    pool = await db.create_pool(settings.database_url)
    context = {
        "pool": pool,
        "transcribers": [E2ETranscriber()],
        "embedder": FakeEmbedder(),
        "youtube": E2EYouTubeResolver(),
        "speaker_extractors": [FakeSpeakerExtractor()],
    }
    try:
        while True:
            worker = build_worker(settings, context=context, burst=True)
            try:
                await worker.main()
            finally:
                await worker.pool.aclose()
            await asyncio.sleep(WORKER_POLL_SECONDS)
    finally:
        await pool.close()


def create_e2e_app() -> FastAPI:
    settings = _e2e_settings()
    app = create_app(
        settings,
        embedder=FakeEmbedder(),
        generators=[FakeGenerator(provider="groq")],
        rewriters=[FakeQueryRewriter()],
        youtube=E2EYouTubeResolver(),
    )
    api_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await _reset(settings, Settings().database_url)
        async with api_lifespan(app):
            worker = asyncio.create_task(_run_worker(settings))
            try:
                yield
            finally:
                worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker
                shutil.rmtree(settings.data_dir, ignore_errors=True)

    app.router.lifespan_context = lifespan
    return app
