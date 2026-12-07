"""Sources, ingestion jobs and Transcript Segments: storage and the ingestion pipeline."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import anyio
import asyncpg

from echolens.transcription import Segment, Transcriber, TranscriptionError

log = logging.getLogger(__name__)

JobStatus = Literal["queued", "transcribing", "ready", "failed"]
SourceKind = Literal["upload"]


@dataclass(frozen=True)
class Source:
    id: uuid.UUID
    kind: SourceKind
    title: str
    language: str | None
    status: JobStatus
    error: str | None
    created_at: datetime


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
SELECT s.id, s.kind, s.title, s.language, s.created_at, j.status, j.error
FROM sources s
JOIN LATERAL (
    SELECT status, error FROM ingestion_jobs
    WHERE source_id = s.id ORDER BY created_at DESC LIMIT 1
) j ON true
"""

_JOB_COLUMNS = "id, source_id, status, error, created_at, updated_at"


def _source(row: asyncpg.Record) -> Source:
    return Source(
        id=row["id"],
        kind=row["kind"],
        title=row["title"],
        language=row["language"],
        status=row["status"],
        error=row["error"],
        created_at=row["created_at"],
    )


def _job(row: asyncpg.Record) -> IngestionJob:
    return IngestionJob(
        id=row["id"],
        source_id=row["source_id"],
        status=row["status"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def create_source(
    pool: asyncpg.Pool, *, source_id: uuid.UUID, kind: SourceKind, title: str, media_path: Path
) -> tuple[Source, IngestionJob]:
    """Record a new Source and its first ingestion job, queued."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO sources (id, kind, title) VALUES ($1, $2, $3)", source_id, kind, title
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
    return _source(source_row), _job(job_row)


async def get_job(pool: asyncpg.Pool, job_id: uuid.UUID) -> IngestionJob | None:
    row = await pool.fetchrow(f"SELECT {_JOB_COLUMNS} FROM ingestion_jobs WHERE id = $1", job_id)
    return _job(row) if row else None


async def get_source(pool: asyncpg.Pool, source_id: uuid.UUID) -> Source | None:
    row = await pool.fetchrow(f"{_SOURCE_SELECT} WHERE s.id = $1", source_id)
    return _source(row) if row else None


async def list_sources(pool: asyncpg.Pool) -> list[Source]:
    rows = await pool.fetch(f"{_SOURCE_SELECT} ORDER BY s.created_at DESC")
    return [_source(row) for row in rows]


async def get_segments(pool: asyncpg.Pool, source_id: uuid.UUID) -> list[Segment]:
    rows = await pool.fetch(
        "SELECT start_seconds, end_seconds, text FROM transcript_segments "
        "WHERE source_id = $1 ORDER BY position",
        source_id,
    )
    return [Segment(r["start_seconds"], r["end_seconds"], r["text"]) for r in rows]


async def _set_status(
    pool: asyncpg.Pool, job_id: uuid.UUID, status: JobStatus, error: str | None = None
) -> None:
    await pool.execute(
        "UPDATE ingestion_jobs SET status = $2, error = $3, updated_at = now() WHERE id = $1",
        job_id,
        status,
        error,
    )


async def run_ingestion(pool: asyncpg.Pool, job_id: uuid.UUID, transcriber: Transcriber) -> None:
    """Transcribe a queued job's media and store its Transcript Segments.

    On success the media file is deleted; on failure it is kept so the job can be retried.
    """
    row = await pool.fetchrow(
        "SELECT source_id, media_path FROM ingestion_jobs WHERE id = $1", job_id
    )
    if row is None:
        log.warning("ingestion job %s not found", job_id)
        return
    source_id: uuid.UUID = row["source_id"]
    media_path = Path(row["media_path"])

    await _set_status(pool, job_id, "transcribing")
    try:
        transcript = await transcriber.transcribe(media_path)
    except TranscriptionError as exc:
        await _set_status(pool, job_id, "failed", str(exc))
        return
    except Exception:
        log.exception("transcription crashed for job %s", job_id)
        await _set_status(pool, job_id, "failed", "Transcription failed unexpectedly.")
        return

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("DELETE FROM transcript_segments WHERE source_id = $1", source_id)
        await conn.executemany(
            "INSERT INTO transcript_segments "
            "(source_id, position, start_seconds, end_seconds, text) VALUES ($1, $2, $3, $4, $5)",
            [
                (source_id, i, s.start_seconds, s.end_seconds, s.text)
                for i, s in enumerate(transcript.segments)
            ],
        )
        await conn.execute(
            "UPDATE sources SET language = $2 WHERE id = $1", source_id, transcript.language
        )
        await conn.execute(
            "UPDATE ingestion_jobs SET status = 'ready', error = NULL, media_path = NULL, "
            "updated_at = now() WHERE id = $1",
            job_id,
        )
    await anyio.Path(media_path).unlink(missing_ok=True)
