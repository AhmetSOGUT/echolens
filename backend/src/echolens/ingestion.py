"""Sources, ingestion jobs and Transcript Segments: storage and the ingestion pipeline."""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import anyio
import asyncpg

from echolens.chunk_index import ChunkIndex
from echolens.chunking import chunk_transcript
from echolens.embedding import Embedder, EmbeddingError
from echolens.transcription import (
    Transcriber,
    TranscriptionError,
    TranscriptSegment,
)

log = logging.getLogger(__name__)

JobStatus = Literal["queued", "transcribing", "indexing", "ready", "failed"]
SourceKind = Literal["upload", "youtube"]

QUEUE_FAILED = "Could not queue the recording for transcription. Please try again."
# The job status of each pipeline stage, and the name its failures use
# ("Transcription failed unexpectedly.", "Indexing was interrupted." ...).
_STAGE_NAMES: dict[JobStatus, str] = {"transcribing": "Transcription", "indexing": "Indexing"}


@dataclass(frozen=True)
class VideoMetadata:
    """What a video platform says about a video Source."""

    video_id: str
    url: str
    title: str
    channel: str
    description: str
    published_on: date | None
    duration_seconds: float | None
    license: str | None  # as the platform reports it; None when it reports none


@dataclass(frozen=True)
class Source:
    id: uuid.UUID
    kind: SourceKind
    title: str
    language: str | None
    status: JobStatus
    error: str | None
    created_at: datetime
    video: VideoMetadata | None


@dataclass(frozen=True)
class CitedSource:
    """What a Citation shows about its Source."""

    title: str
    kind: SourceKind
    channel: str | None
    video_id: str | None


@dataclass(frozen=True)
class IngestionJob:
    id: uuid.UUID
    source_id: uuid.UUID
    status: JobStatus
    error: str | None
    created_at: datetime
    updated_at: datetime


# The status of a Source is the status of its latest ingestion job.
_SOURCE_SELECT = """
SELECT s.id, s.kind, s.title, s.language, s.created_at, j.status, j.error,
       s.video_id, s.url, s.channel, s.description, s.published_on, s.duration_seconds,
       s.license
FROM sources s
JOIN LATERAL (
    SELECT status, error FROM ingestion_jobs
    WHERE source_id = s.id ORDER BY created_at DESC LIMIT 1
) j ON true
"""

_JOB_COLUMNS = "id, source_id, status, error, created_at, updated_at"


def _video_columns(video: VideoMetadata | None) -> tuple[object, ...]:
    """The `sources` video columns, in insert order (all NULL for non-video Sources)."""
    if video is None:
        return (None,) * 7
    return (
        video.video_id,
        video.url,
        video.channel,
        video.description,
        video.published_on,
        video.duration_seconds,
        video.license,
    )


def _source(row: asyncpg.Record) -> Source:
    video = None
    if row["video_id"] is not None:
        video = VideoMetadata(
            video_id=row["video_id"],
            url=row["url"],
            title=row["title"],
            channel=row["channel"],
            description=row["description"],
            published_on=row["published_on"],
            duration_seconds=row["duration_seconds"],
            license=row["license"],
        )
    return Source(
        id=row["id"],
        kind=row["kind"],
        title=row["title"],
        language=row["language"],
        status=row["status"],
        error=row["error"],
        created_at=row["created_at"],
        video=video,
    )


async def create_source(
    pool: asyncpg.Pool,
    *,
    source_id: uuid.UUID,
    kind: SourceKind,
    title: str,
    media_path: Path,
    video: VideoMetadata | None = None,
) -> tuple[Source, IngestionJob]:
    """Record a new Source and its first ingestion job, queued."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO sources (id, kind, title, video_id, url, channel, description, "
            "published_on, duration_seconds, license) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
            source_id,
            kind,
            title,
            *_video_columns(video),
        )
        job_row = await conn.fetchrow(
            f"INSERT INTO ingestion_jobs (id, source_id, status, media_path) "
            f"VALUES ($1, $2, 'queued', $3) RETURNING {_JOB_COLUMNS}",
            uuid.uuid4(),
            source_id,
            str(media_path),
        )
        source_row = await conn.fetchrow(f"{_SOURCE_SELECT} WHERE s.id = $1", source_id)
    assert job_row is not None and source_row is not None
    return _source(source_row), IngestionJob(**job_row)


async def get_job(pool: asyncpg.Pool, job_id: uuid.UUID) -> IngestionJob | None:
    row = await pool.fetchrow(f"SELECT {_JOB_COLUMNS} FROM ingestion_jobs WHERE id = $1", job_id)
    return IngestionJob(**row) if row else None


async def get_source(pool: asyncpg.Pool, source_id: uuid.UUID) -> Source | None:
    row = await pool.fetchrow(f"{_SOURCE_SELECT} WHERE s.id = $1", source_id)
    return _source(row) if row else None


async def list_sources(pool: asyncpg.Pool) -> list[Source]:
    rows = await pool.fetch(f"{_SOURCE_SELECT} ORDER BY s.created_at DESC")
    return [_source(row) for row in rows]


async def get_cited_sources(
    pool: asyncpg.Pool, source_ids: set[uuid.UUID]
) -> dict[uuid.UUID, CitedSource]:
    rows = await pool.fetch(
        "SELECT id, title, kind, channel, video_id FROM sources WHERE id = ANY($1::uuid[])",
        list(source_ids),
    )
    return {
        row["id"]: CitedSource(
            title=row["title"], kind=row["kind"], channel=row["channel"], video_id=row["video_id"]
        )
        for row in rows
    }


async def get_segments(pool: asyncpg.Pool, source_id: uuid.UUID) -> list[TranscriptSegment]:
    rows = await pool.fetch(
        "SELECT start_seconds, end_seconds, text FROM transcript_segments "
        "WHERE source_id = $1 ORDER BY position",
        source_id,
    )
    return [TranscriptSegment(**row) for row in rows]


async def fail_job(pool: asyncpg.Pool, job_id: uuid.UUID, error: str) -> None:
    """End a job as failed and delete its media (retrying means uploading again)."""
    row = await pool.fetchrow(
        "UPDATE ingestion_jobs j SET status = 'failed', error = $2, media_path = NULL, "
        "updated_at = now() FROM ingestion_jobs previous "
        "WHERE j.id = $1 AND previous.id = j.id "
        "RETURNING previous.media_path",
        job_id,
        error,
    )
    if row and row["media_path"]:
        await anyio.Path(row["media_path"]).unlink(missing_ok=True)


async def fail_interrupted_jobs(pool: asyncpg.Pool) -> int:
    """Fail jobs a dead worker left mid-way. Call only when no other worker runs."""
    rows = await pool.fetch(
        "SELECT id, status FROM ingestion_jobs WHERE status = ANY($1::text[]) ORDER BY created_at",
        list(_STAGE_NAMES),
    )
    for row in rows:
        stage_name = _STAGE_NAMES[row["status"]]
        await fail_job(pool, row["id"], f"{stage_name} was interrupted by a worker restart.")
    return len(rows)


async def run_ingestion(
    pool: asyncpg.Pool,
    job_id: uuid.UUID,
    *,
    transcriber: Transcriber,
    embedder: Embedder,
    index: ChunkIndex,
) -> None:
    """Transcribe a queued job's media, store its Transcript Segments, then chunk and index
    them for retrieval.

    The job always ends `ready` or `failed`, and its media file is deleted either way.
    """
    # Claim the job: only a queued job moves to transcribing, so a duplicate run is a no-op.
    row = await pool.fetchrow(
        "UPDATE ingestion_jobs SET status = 'transcribing', updated_at = now() "
        "WHERE id = $1 AND status = 'queued' RETURNING source_id, media_path",
        job_id,
    )
    if row is None:
        log.warning("ingestion job %s is missing or not queued; skipping", job_id)
        return
    source_id: uuid.UUID = row["source_id"]
    media_path = Path(row["media_path"])

    stage: JobStatus = "transcribing"
    try:
        transcript = await transcriber.transcribe(media_path)
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM transcript_segments WHERE source_id = $1", source_id)
            await conn.executemany(
                "INSERT INTO transcript_segments (source_id, position, start_seconds, "
                "end_seconds, text) VALUES ($1, $2, $3, $4, $5)",
                [
                    (source_id, i, s.start_seconds, s.end_seconds, s.text)
                    for i, s in enumerate(transcript.segments)
                ],
            )
            await conn.execute(
                "UPDATE sources SET language = $2 WHERE id = $1", source_id, transcript.language
            )
            await conn.execute(
                "UPDATE ingestion_jobs SET status = 'indexing', media_path = NULL, "
                "updated_at = now() WHERE id = $1",
                job_id,
            )
        await anyio.Path(media_path).unlink(missing_ok=True)

        stage = "indexing"
        chunks = chunk_transcript(transcript.segments)
        vectors = await embedder.embed_documents([c.text for c in chunks]) if chunks else []
        await index.replace_source(source_id, chunks, vectors)
        await pool.execute(
            "UPDATE ingestion_jobs SET status = 'ready', error = NULL, updated_at = now() "
            "WHERE id = $1",
            job_id,
        )
    except (TranscriptionError, EmbeddingError) as exc:
        await fail_job(pool, job_id, str(exc))
    except asyncio.CancelledError:
        # arq cancels jobs on timeout or shutdown; record it before letting the cancel through.
        await asyncio.shield(fail_job(pool, job_id, f"{_STAGE_NAMES[stage]} was interrupted."))
        raise
    except Exception:
        log.exception("ingestion crashed for job %s while %s", job_id, stage)
        await fail_job(pool, job_id, f"{_STAGE_NAMES[stage]} failed unexpectedly.")
