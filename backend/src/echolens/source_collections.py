"""Collections: named groups of Sources that questions can be scoped to."""

import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg
from asyncpg.pool import PoolConnectionProxy


@dataclass(frozen=True)
class Collection:
    id: uuid.UUID
    name: str
    created_at: datetime
    source_count: int


class NameTaken(Exception):
    """Another Collection already has this name (names are compared ignoring case)."""

    def __init__(self, name: str) -> None:
        super().__init__(f"A Collection named '{name}' already exists.")


class UnknownCollection(LookupError):
    """There is no Collection with that id."""


_SELECT = """
SELECT c.id, c.name, c.created_at,
       (SELECT count(*) FROM collection_sources cs WHERE cs.collection_id = c.id)::int
           AS source_count
FROM collections c
"""


async def create(pool: asyncpg.Pool, name: str) -> Collection:
    """Raises NameTaken when another Collection has the name."""
    collection_id = uuid.uuid4()
    try:
        await pool.execute(
            "INSERT INTO collections (id, name) VALUES ($1, $2)", collection_id, name
        )
    except asyncpg.UniqueViolationError as exc:
        raise NameTaken(name) from exc
    collection = await get(pool, collection_id)
    assert collection is not None
    return collection


async def get(pool: asyncpg.Pool, collection_id: uuid.UUID) -> Collection | None:
    row = await pool.fetchrow(f"{_SELECT} WHERE c.id = $1", collection_id)
    return Collection(**row) if row else None


async def list_all(pool: asyncpg.Pool) -> list[Collection]:
    rows = await pool.fetch(f"{_SELECT} ORDER BY lower(c.name), c.created_at")
    return [Collection(**row) for row in rows]


async def rename(pool: asyncpg.Pool, collection_id: uuid.UUID, name: str) -> Collection | None:
    """The renamed Collection, or None when there is none with that id. Raises NameTaken
    when another Collection has the name."""
    try:
        updated = await pool.execute(
            "UPDATE collections SET name = $2 WHERE id = $1", collection_id, name
        )
    except asyncpg.UniqueViolationError as exc:
        raise NameTaken(name) from exc
    return await get(pool, collection_id) if updated != "UPDATE 0" else None


async def source_ids(pool: asyncpg.Pool, collection_id: uuid.UUID) -> set[uuid.UUID]:
    """The Sources in a Collection. Raises UnknownCollection when there is no such
    Collection."""
    async with pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
        if not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM collections WHERE id = $1)", collection_id
        ):
            raise UnknownCollection(collection_id)
        rows = await conn.fetch(
            "SELECT source_id FROM collection_sources WHERE collection_id = $1", collection_id
        )
    return {row["source_id"] for row in rows}


async def delete(pool: asyncpg.Pool, collection_id: uuid.UUID) -> bool:
    """Delete a Collection; its Sources stay. False when there is none with that id."""
    deleted: str = await pool.execute("DELETE FROM collections WHERE id = $1", collection_id)
    return deleted != "DELETE 0"


async def remove_source(pool: asyncpg.Pool, collection_id: uuid.UUID, source_id: uuid.UUID) -> bool:
    """Take a Source out of a Collection. False when it wasn't in it."""
    removed: str = await pool.execute(
        "DELETE FROM collection_sources WHERE collection_id = $1 AND source_id = $2",
        collection_id,
        source_id,
    )
    return removed != "DELETE 0"


async def add_source(
    conn: "PoolConnectionProxy[asyncpg.Record]",
    collection_id: uuid.UUID | None,
    source_id: uuid.UUID,
) -> None:
    """Put a Source in a Collection; a no-op when it is already there, or when no Collection
    is given. Raises UnknownCollection when there is no such Collection."""
    if collection_id is None:
        return
    try:
        await conn.execute(
            "INSERT INTO collection_sources (collection_id, source_id) VALUES ($1, $2) "
            "ON CONFLICT DO NOTHING",
            collection_id,
            source_id,
        )
    except asyncpg.ForeignKeyViolationError as exc:
        raise UnknownCollection(collection_id) from exc
