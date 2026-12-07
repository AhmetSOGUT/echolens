"""Readiness checks: can the API reach every service it depends on?"""

import asyncio
from collections.abc import Awaitable, Callable

import asyncpg
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis

from echolens.config import Settings

Check = Callable[[Settings], Awaitable[None]]


async def _check_database(settings: Settings) -> None:
    conn = await asyncpg.connect(settings.database_url, timeout=settings.dependency_timeout_seconds)
    try:
        await conn.fetchval("SELECT 1")
    finally:
        await conn.close()


async def _check_vector_store(settings: Settings) -> None:
    client = AsyncQdrantClient(
        url=settings.qdrant_url, timeout=max(1, round(settings.dependency_timeout_seconds))
    )
    try:
        await client.get_collections()
    finally:
        await client.close()


async def _check_queue(settings: Settings) -> None:
    redis = Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=settings.dependency_timeout_seconds,
        socket_timeout=settings.dependency_timeout_seconds,
    )
    try:
        await redis.ping()
    finally:
        await redis.aclose()


CHECKS: dict[str, Check] = {
    "database": _check_database,
    "vector_store": _check_vector_store,
    "queue": _check_queue,
}


async def _run(check: Check, settings: Settings) -> str:
    try:
        await asyncio.wait_for(check(settings), timeout=settings.dependency_timeout_seconds + 1)
    except Exception as exc:
        return f"error: {type(exc).__name__}"
    return "ok"


async def check_dependencies(settings: Settings) -> dict[str, str]:
    """Run every check concurrently; map each dependency to "ok" or a short error."""
    results = await asyncio.gather(*(_run(check, settings) for check in CHECKS.values()))
    return dict(zip(CHECKS, results, strict=True))
