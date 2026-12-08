"""Background ingestion worker. Run with `python -m echolens.worker`."""

import logging
import uuid
from typing import Any

from arq.worker import Worker, func

from echolens import db, ingestion
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.embedders import build_embedder
from echolens.generators import build_speaker_extractors
from echolens.logs import configure_logging
from echolens.queue import INGEST_TASK, redis_settings
from echolens.transcribers import build_transcribers
from echolens.youtube import YtDlpResolver

log = logging.getLogger(__name__)

# Transcribing a multi-hour recording on CPU can take a long time.
JOB_TIMEOUT_SECONDS = 6 * 60 * 60


async def ingest(ctx: dict[str, Any], job_id: str) -> None:
    await ingestion.run_ingestion(
        ctx["pool"],
        uuid.UUID(job_id),
        transcribers=ctx["transcribers"],
        embedder=ctx["embedder"],
        index=ctx["index"],
        youtube=ctx["youtube"],
        speaker_extractors=ctx["speaker_extractors"],
        media_dir=ctx["media_dir"],
        kept_audio_dir=ctx["kept_audio_dir"],
        license_policy=ctx["license_policy"],
    )


def build_worker(
    settings: Settings, *, context: dict[str, Any] | None = None, burst: bool = False
) -> Worker:
    """An arq worker for the ingestion queue.

    Without `context` (a pool, transcribers, an embedder, a YouTube resolver and speaker
    extractors; the transcribers and extractors are chains, tried in order), it opens its
    own database pool and builds the configured providers. The chunk index, the media
    directory, the keep-audio setting and the license policy always come from `settings`.
    """
    owns_resources = context is None

    # arq requires these hooks' parameter to be named `ctx`.
    async def on_startup(ctx: dict[Any, Any]) -> None:
        if owns_resources:
            ctx["pool"] = await db.create_pool(settings.database_url)
            ctx["transcribers"] = build_transcribers(settings)
            ctx["embedder"] = build_embedder(settings)
            ctx["youtube"] = YtDlpResolver(max_duration_seconds=settings.max_video_seconds)
            ctx["speaker_extractors"] = build_speaker_extractors(settings)
        ctx["media_dir"] = settings.uploads_dir
        ctx["license_policy"] = settings.license_policy
        ctx["kept_audio_dir"] = settings.kept_audio_dir if settings.keep_audio else None
        ctx["index"] = await ChunkIndex.open(
            url=settings.qdrant_url, collection=settings.qdrant_collection
        )
        # A single worker runs at a time, so anything still transcribing was orphaned.
        if failed := await ingestion.fail_interrupted_jobs(ctx["pool"]):
            log.warning("marked %d interrupted ingestion job(s) as failed", failed)

    async def on_shutdown(ctx: dict[Any, Any]) -> None:
        await ctx["index"].close()
        if owns_resources:
            await ctx["pool"].close()

    return Worker(
        functions=[func(ingest, name=INGEST_TASK, max_tries=1)],
        # One recording at a time: transcription takes all the CPU, or the GPU's memory.
        max_jobs=1,
        queue_name=settings.queue_name,
        redis_settings=redis_settings(settings),
        ctx=dict(context) if context else None,
        on_startup=on_startup,
        on_shutdown=on_shutdown,
        burst=burst,
        job_timeout=JOB_TIMEOUT_SECONDS,
        handle_signals=not burst,
    )


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_format)
    # arq binds the worker to the event loop at construction, so let it run its own loop.
    build_worker(settings).run()


if __name__ == "__main__":
    main()
