"""The ingestion job queue (arq on Redis)."""

import uuid

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from echolens.config import Settings

INGEST_TASK = "ingest"


def redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


class IngestionQueue:
    """Enqueues ingestion jobs. Connects lazily, so the API starts (and can report
    "not ready") even while Redis is down."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._redis: ArqRedis | None = None

    async def enqueue(self, job_id: uuid.UUID) -> None:
        if self._redis is None:
            self._redis = await create_pool(
                redis_settings(self._settings), default_queue_name=self._settings.queue_name
            )
        # The arq job id is the ingestion job id, so a job is never queued twice.
        await self._redis.enqueue_job(INGEST_TASK, str(job_id), _job_id=str(job_id))

    async def aclose(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None
