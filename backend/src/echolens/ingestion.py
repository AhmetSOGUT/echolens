"""Sources, ingestion jobs and Transcript Segments: storage and the ingestion pipeline."""

import asyncio
import functools
import logging
import shutil
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import anyio
import anyio.to_thread
import asyncpg
from asyncpg.pool import PoolConnectionProxy

from echolens import source_collections
from echolens.chunk_index import ChunkIndex
from echolens.chunking import chunk_transcript
from echolens.embedding import Embedder, EmbeddingError
from echolens.licensing import LicensePolicy, LicenseRejected, check_license
from echolens.providers import ProvidersExhausted, first_available
from echolens.sources import SourceKind, VideoMetadata
from echolens.speakers import SpeakerExtractionError, SpeakerExtractor, Speakers
from echolens.transcription import (
    Transcriber,
    TranscriptionError,
    TranscriptSegment,
    parts_dir_for,
    transcribe_recording,
)
from echolens.youtube import (
    DownloadedAudio,
    VideoUnavailable,
    YouTubeResolver,
    parse_video_id,
    watch_url,
)

log = logging.getLogger(__name__)

JobStatus = Literal["queued", "downloading", "transcribing", "indexing", "ready", "failed"]

QUEUE_FAILED = "Could not queue the recording for transcription. Please try again."
# The job status of each pipeline stage, and the name its failures use
# ("Download failed unexpectedly.", "Indexing was interrupted." ...).
_STAGE_NAMES: dict[JobStatus, str] = {
    "downloading": "Download",
    "transcribing": "Transcription",
    "indexing": "Indexing",
}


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
    speakers: Speakers  # as extracted from the video's metadata; empty when unknown
    collection_ids: list[uuid.UUID]  # the Collections it is in, in the order it joined them


@dataclass(frozen=True)
class CitedSource:
    """What a Citation shows about its Source."""

    title: str
    kind: SourceKind
    channel: str | None
    video_id: str | None
    speakers: Speakers
    language: str | None  # the transcript's language code, when known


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
       s.license, s.hosts, s.guests,
       ARRAY(SELECT collection_id FROM collection_sources
             WHERE source_id = s.id ORDER BY added_at) AS collection_ids
FROM sources s
JOIN LATERAL (
    SELECT status, error FROM ingestion_jobs
    WHERE source_id = s.id ORDER BY created_at DESC LIMIT 1
) j ON true
"""

_JOB_COLUMNS = "id, source_id, status, error, created_at, updated_at"


def _speakers(row: asyncpg.Record) -> Speakers:
    return Speakers(hosts=list(row["hosts"]), guests=list(row["guests"]))


def _source(row: asyncpg.Record) -> Source:
    video = None
    # A YouTube Source has its video id from the start; the rest arrives with the download.
    if row["url"] is not None:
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
        speakers=_speakers(row),
        collection_ids=list(row["collection_ids"]),
    )


async def create_source(
    pool: asyncpg.Pool,
    *,
    source_id: uuid.UUID,
    kind: SourceKind,
    title: str,
    media_path: Path,
    collection_id: uuid.UUID | None = None,
) -> tuple[Source, IngestionJob]:
    """Record a new Source with its media already stored (an upload), in the given
    Collection, and its first ingestion job, queued. YouTube Sources are added with
    `add_youtube_source`.

    Raises UnknownCollection, recording nothing, when there is no such Collection."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO sources (id, kind, title) VALUES ($1, $2, $3)", source_id, kind, title
        )
        await source_collections.add_source(conn, collection_id, source_id)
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


async def add_youtube_source(
    pool: asyncpg.Pool, video_id: str, collection_id: uuid.UUID | None = None
) -> tuple[Source, IngestionJob, bool]:
    """The Source of a YouTube video and its latest job: a new one, queued, unless the
    video is already in the archive. The flag says whether it was created. Either way the
    Source ends up in the given Collection.

    Raises UnknownCollection, recording nothing, when there is no such Collection."""
    url = watch_url(video_id)
    async with pool.acquire() as conn, conn.transaction():
        # Serialise adds of the same video, so two at once can't both create it.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"youtube:{video_id}")
        source_row = await conn.fetchrow(
            f"{_SOURCE_SELECT} WHERE s.video_id = $1 ORDER BY s.created_at LIMIT 1", video_id
        )
        if source_row is not None:
            await source_collections.add_source(conn, collection_id, source_row["id"])
            source_row = await conn.fetchrow(f"{_SOURCE_SELECT} WHERE s.id = $1", source_row["id"])
            assert source_row is not None
            job_row = await conn.fetchrow(
                f"SELECT {_JOB_COLUMNS} FROM ingestion_jobs WHERE source_id = $1 "
                "ORDER BY created_at DESC LIMIT 1",
                source_row["id"],
            )
            assert job_row is not None
            return _source(source_row), IngestionJob(**job_row), False
        source_id = uuid.uuid4()
        await conn.execute(
            "INSERT INTO sources (id, kind, title, video_id) VALUES ($1, 'youtube', $2, $3)",
            source_id,
            url,
            video_id,
        )
        await source_collections.add_source(conn, collection_id, source_id)
        job_row = await conn.fetchrow(
            f"INSERT INTO ingestion_jobs (id, source_id, status, source_url) "
            f"VALUES ($1, $2, 'queued', $3) RETURNING {_JOB_COLUMNS}",
            uuid.uuid4(),
            source_id,
            url,
        )
        source_row = await conn.fetchrow(f"{_SOURCE_SELECT} WHERE s.id = $1", source_id)
    assert job_row is not None and source_row is not None
    return _source(source_row), IngestionJob(**job_row), True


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
        "SELECT id, title, kind, channel, video_id, hosts, guests, language FROM sources "
        "WHERE id = ANY($1::uuid[])",
        list(source_ids),
    )
    return {
        row["id"]: CitedSource(
            title=row["title"],
            kind=row["kind"],
            channel=row["channel"],
            video_id=row["video_id"],
            speakers=_speakers(row),
            language=row["language"],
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


async def delete_source(
    pool: asyncpg.Pool, index: ChunkIndex, source_id: uuid.UUID, *, kept_audio_dir: Path
) -> bool:
    """Delete a Source and everything held about it: its rows (jobs, Transcript Segments,
    Collection memberships), its chunks in the index, its stored media and its kept audio.
    False when there is no such Source.

    The index is cleared before the rows are committed, so a failure deletes nothing. A
    worker still ingesting the Source finds its job gone and clears what it indexed.
    """
    async with pool.acquire() as conn, conn.transaction():
        media_paths = [
            row["media_path"]
            for row in await conn.fetch(
                "SELECT media_path FROM ingestion_jobs WHERE source_id = $1 FOR UPDATE",
                source_id,
            )
            if row["media_path"] is not None
        ]
        deleted = await conn.execute("DELETE FROM sources WHERE id = $1", source_id)
        if deleted == "DELETE 0":
            return False
        await index.delete_source(source_id)
    await _remove_files(source_id, map(Path, media_paths), kept_audio_dir)
    return True


async def _remove_files(
    source_id: uuid.UUID, media_paths: Iterable[Path], kept_audio_dir: Path | None
) -> None:
    """Delete a Source's media files (with any parts split from them) and its kept audio."""
    for media_path in media_paths:
        await anyio.Path(media_path).unlink(missing_ok=True)
        await anyio.to_thread.run_sync(
            functools.partial(shutil.rmtree, parts_dir_for(media_path), ignore_errors=True)
        )
    if kept_audio_dir is not None:
        async for kept in anyio.Path(kept_audio_dir).glob(f"{source_id}.*"):
            await kept.unlink(missing_ok=True)


class _SourceDeleted(Exception):
    """The Source was deleted while its job ran: the job's row is gone."""


class NotRetryable(Exception):
    """The Source's ingestion can't be retried. The message says why."""


async def ready_source_ids(pool: asyncpg.Pool) -> list[uuid.UUID]:
    """The Sources whose latest ingestion job is ready: the searchable ones, oldest first."""
    rows = await pool.fetch(
        f"SELECT id FROM ({_SOURCE_SELECT}) ready WHERE status = 'ready' ORDER BY created_at"
    )
    return [row["id"] for row in rows]


async def reindex(pool: asyncpg.Pool, index: ChunkIndex, embedder: Embedder) -> int:
    """Rebuild the index from the stored transcripts, with `embedder`: after switching
    embedding models, or to add what an index built by an older EchoLens lacks (hybrid
    search's sparse vectors). Nothing is transcribed again. Searches find less until it
    finishes; run it again if it fails. Only ready Sources are indexed: a failed one stays
    unsearchable until it is retried. The number of Sources indexed."""
    source_ids = await ready_source_ids(pool)
    await index.drop()
    for source_id in source_ids:
        chunks = chunk_transcript(await get_segments(pool, source_id))
        vectors = await embedder.embed_documents([c.text for c in chunks]) if chunks else []
        await index.replace_source(source_id, chunks, vectors)
    return len(source_ids)


async def fail_job(pool: asyncpg.Pool, job_id: uuid.UUID, error: str) -> None:
    """End a job as failed. Its media stays, so the job can be retried (`retry_source`)."""
    row = await pool.fetchrow(
        "UPDATE ingestion_jobs SET status = 'failed', error = $2, updated_at = now() "
        "WHERE id = $1 RETURNING media_path",
        job_id,
        error,
    )
    if row and row["media_path"]:
        # Parts a worker killed mid-split left behind (see `transcribe_recording`).
        parts_dir = parts_dir_for(Path(row["media_path"]))
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(parts_dir, ignore_errors=True))


async def retry_source(pool: asyncpg.Pool, source_id: uuid.UUID) -> tuple[Source, IngestionJob]:
    """Queue a failed Source's latest job again: from its stored media or its URL, or, when
    indexing failed, from its stored Transcript Segments.

    Raises LookupError for an unknown Source, NotRetryable when its latest job hasn't failed
    or nothing is left to ingest it from.
    """
    async with pool.acquire() as conn, conn.transaction():
        job = await conn.fetchrow(
            "SELECT id, status, media_path, source_url FROM ingestion_jobs WHERE source_id = $1 "
            "ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
            source_id,
        )
        if job is None:
            raise LookupError(source_id)
        if job["status"] != "failed":
            raise NotRetryable("Only a Source whose ingestion failed can be retried.")
        transcribed = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM transcript_segments WHERE source_id = $1)", source_id
        )
        if job["media_path"] is None and job["source_url"] is None and not transcribed:
            raise NotRetryable("This recording is no longer stored. Please upload it again.")
        job_row = await conn.fetchrow(
            "UPDATE ingestion_jobs SET status = 'queued', error = NULL, updated_at = now() "
            f"WHERE id = $1 RETURNING {_JOB_COLUMNS}",
            job["id"],
        )
        source_row = await conn.fetchrow(f"{_SOURCE_SELECT} WHERE s.id = $1", source_id)
    assert job_row is not None and source_row is not None
    return _source(source_row), IngestionJob(**job_row)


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
    transcribers: Sequence[Transcriber],
    embedder: Embedder,
    index: ChunkIndex,
    youtube: YouTubeResolver,
    speaker_extractors: Sequence[SpeakerExtractor],
    media_dir: Path,
    kept_audio_dir: Path | None = None,
    license_policy: LicensePolicy = "warn",
) -> None:
    """Download a queued job's media if it was added by URL, transcribe it, store its
    Transcript Segments, then chunk and index them for retrieval.

    The job always ends `ready` or `failed`. Once transcribed, its media file is deleted,
    or moved into `kept_audio_dir` (named by the Source's id) when that is given. A failed
    job keeps its media for a retry. A video the license policy refuses fails before its
    audio is downloaded. A downloaded video's host and guest names are extracted from its
    metadata; ingestion goes on without them when that fails.
    """
    # Claim the job: only a queued job moves on, so a duplicate run is a no-op.
    row = await pool.fetchrow(
        # With no media, a Source whose Transcript Segments are stored (a retry after indexing
        # failed) is only indexed again; otherwise its media is downloaded first.
        "UPDATE ingestion_jobs j SET updated_at = now(), status = CASE "
        "WHEN media_path IS NOT NULL THEN 'transcribing' "
        "WHEN EXISTS (SELECT 1 FROM transcript_segments t WHERE t.source_id = j.source_id) "
        "THEN 'indexing' ELSE 'downloading' END "
        "WHERE id = $1 AND status = 'queued' RETURNING source_id, media_path, source_url, status",
        job_id,
    )
    if row is None:
        log.warning(
            "ingestion job %s is missing or not queued; skipping",
            job_id,
            extra={"event": "ingestion.skipped", "job_id": str(job_id)},
        )
        return
    source_id: uuid.UUID = row["source_id"]

    stage: JobStatus = row["status"]
    media_path: Path | None = None
    began = time.monotonic()
    fields = {"job_id": str(job_id), "source_id": str(source_id)}
    log.info(
        "ingestion job %s started: %s",
        job_id,
        stage,
        extra={"event": "ingestion.started", "stage": stage, **fields},
    )

    def elapsed() -> float:
        return round(time.monotonic() - began, 3)

    def log_stage(to: JobStatus) -> None:
        log.info(
            "ingestion job %s: %s",
            job_id,
            to,
            extra={"event": "ingestion.stage", "stage": to, **fields},
        )

    def log_failure(error: str, *, crashed: bool = False) -> None:
        log.log(
            logging.ERROR,
            "ingestion job %s failed while %s: %s",
            job_id,
            stage,
            error,
            exc_info=crashed,
            extra={
                "event": "ingestion.failed",
                "stage": stage,
                "error": error,
                "duration_seconds": elapsed(),
                **fields,
            },
        )

    try:
        if stage == "indexing":
            segments = await get_segments(pool, source_id)
        else:
            if row["media_path"] is None:
                audio = await _download(
                    pool,
                    job_id,
                    source_id,
                    row["source_url"],
                    youtube=youtube,
                    media_dir=media_dir,
                    license_policy=license_policy,
                )
                media_path = audio.path
                stage = "transcribing"
                log_stage(stage)
                await _name_speakers(pool, source_id, audio.metadata, speaker_extractors)
            else:
                media_path = Path(row["media_path"])

            transcript = await transcribe_recording(transcribers, media_path)
            async with pool.acquire() as conn, conn.transaction():
                # Lock the job: if the Source was deleted meanwhile it is gone, and a delete
                # from now on waits for this to commit, then deletes what it stored.
                locked = await conn.fetchval(
                    "SELECT 1 FROM ingestion_jobs WHERE id = $1 FOR UPDATE", job_id
                )
                if locked is None:
                    raise _SourceDeleted
                if kept_audio_dir is not None:
                    # Move it before the job forgets its path, so a failed move still lets
                    # `fail_job` delete the upload.
                    await _keep_audio(media_path, source_id, kept_audio_dir)
                await conn.execute(
                    "DELETE FROM transcript_segments WHERE source_id = $1", source_id
                )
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
            await anyio.Path(media_path).unlink(missing_ok=True)  # gone if it was kept
            segments = transcript.segments

        if stage != "indexing":
            stage = "indexing"
            log_stage(stage)
        chunks = chunk_transcript(segments)
        vectors = await embedder.embed_documents([c.text for c in chunks]) if chunks else []
        await index.replace_source(source_id, chunks, vectors)
        finished = await pool.execute(
            "UPDATE ingestion_jobs SET status = 'ready', error = NULL, updated_at = now() "
            "WHERE id = $1",
            job_id,
        )
        if finished == "UPDATE 0":
            raise _SourceDeleted
        log.info(
            "ingestion job %s is ready",
            job_id,
            extra={
                "event": "ingestion.ready",
                "segments": len(segments),
                "chunks": len(chunks),
                "duration_seconds": elapsed(),
                **fields,
            },
        )
    except _SourceDeleted:
        # `delete_source` may have run before this job stored or indexed anything.
        log.info(
            "Source %s was deleted while %s; discarding what its job made",
            source_id,
            stage,
            extra={"event": "ingestion.discarded", "stage": stage, **fields},
        )
        await index.delete_source(source_id)
        await _remove_files(source_id, [media_path] if media_path else [], kept_audio_dir)
    except (VideoUnavailable, LicenseRejected, TranscriptionError, EmbeddingError) as exc:
        log_failure(str(exc))
        await fail_job(pool, job_id, str(exc))
    except asyncio.CancelledError:
        # arq cancels jobs on timeout or shutdown; record it before letting the cancel through.
        error = f"{_STAGE_NAMES[stage]} was interrupted."
        log_failure(error)
        await asyncio.shield(fail_job(pool, job_id, error))
        raise
    except Exception:
        error = f"{_STAGE_NAMES[stage]} failed unexpectedly."
        log_failure(error, crashed=True)
        await fail_job(pool, job_id, error)


async def _keep_audio(media_path: Path, source_id: uuid.UUID, kept_audio_dir: Path) -> None:
    """Move a Source's original media file into `kept_audio_dir`, named by Source id."""
    await anyio.Path(kept_audio_dir).mkdir(parents=True, exist_ok=True)
    kept = kept_audio_dir / f"{source_id}{media_path.suffix}"
    # A rename when both share the data volume; a copy when they are separate mounts.
    await anyio.to_thread.run_sync(shutil.move, media_path, kept)


async def _download(
    pool: asyncpg.Pool,
    job_id: uuid.UUID,
    source_id: uuid.UUID,
    source_url: str,
    *,
    youtube: YouTubeResolver,
    media_dir: Path,
    license_policy: LicensePolicy,
) -> DownloadedAudio:
    """Download a YouTube Source's audio, record its video metadata and hand the job on to
    transcription. Raises _SourceDeleted, with the audio deleted, when the Source is gone.

    Raises LicenseRejected, with the video's metadata recorded, when the license policy
    refuses the video."""
    video_id = parse_video_id(source_url)
    if video_id is None:
        raise VideoUnavailable("That is not a YouTube video URL.")
    await anyio.Path(media_dir).mkdir(parents=True, exist_ok=True)
    try:
        audio = await youtube.download_audio(
            video_id,
            media_dir / str(source_id),
            check=lambda video: check_license(video, license_policy),
        )
    except LicenseRejected as exc:
        async with pool.acquire() as conn:
            await _record_video(conn, source_id, exc.video)
        raise
    try:
        async with pool.acquire() as conn, conn.transaction():
            await _record_video(conn, source_id, audio.metadata)
            handed_on = await conn.execute(
                "UPDATE ingestion_jobs SET status = 'transcribing', media_path = $2, "
                "updated_at = now() WHERE id = $1",
                job_id,
                str(audio.path),
            )
            if handed_on == "UPDATE 0":
                raise _SourceDeleted
    except BaseException:
        await anyio.Path(audio.path).unlink(missing_ok=True)
        raise
    return audio


async def _name_speakers(
    pool: asyncpg.Pool,
    source_id: uuid.UUID,
    video: VideoMetadata,
    extractors: Sequence[SpeakerExtractor],
) -> None:
    """Store the host and guest names the video's title and description mention, as named
    by the first extractor in the chain that is available. A failure leaves the Source
    without names; it never fails the ingestion."""
    no_speakers = {"event": "ingestion.no_speakers", "source_id": str(source_id)}
    try:
        speakers, _ = await first_available(
            "speaker name", extractors, lambda e: e.extract(video.title, video.description)
        )
    except (SpeakerExtractionError, ProvidersExhausted) as exc:  # expected: no API key...
        log.warning(
            "no speaker names for Source %s: %s",
            source_id,
            exc,
            extra=no_speakers,
        )
        return
    except Exception:
        log.exception(
            "speaker name extraction crashed for Source %s",
            source_id,
            extra=no_speakers,
        )
        return
    await pool.execute(
        "UPDATE sources SET hosts = $2, guests = $3 WHERE id = $1",
        source_id,
        speakers.hosts,
        speakers.guests,
    )


async def _record_video(
    conn: "PoolConnectionProxy[asyncpg.Record]", source_id: uuid.UUID, video: VideoMetadata
) -> None:
    """Store a YouTube Source's video metadata, its license included."""
    await conn.execute(
        "UPDATE sources SET title = $2, video_id = $3, url = $4, channel = $5, "
        "description = $6, published_on = $7, duration_seconds = $8, license = $9 "
        "WHERE id = $1",
        source_id,
        video.title,
        video.video_id,
        video.url,
        video.channel,
        video.description,
        video.published_on,
        video.duration_seconds,
        video.license,
    )
