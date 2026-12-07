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
        """Queue a job. Running it twice is harmless: the worker only claims queued jobs."""
        if self._redis is None:
            connection = redis_settings(self._settings)
            # An upload request is waiting: fail fast rather than retry for seconds.
            connection.conn_retries = 1
            self._redis = await create_pool(
                connection, default_queue_name=self._settings.queue_name
            )
        await self._redis.enqueue_job(INGEST_TASK, str(job_id))

    async def aclose(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None
