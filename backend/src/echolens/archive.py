"""The archive as a portable bundle: everything a deployment shows and searches, for the
public demo to start from a pre-built, read-only archive (#20, #22).

A bundle is a gzipped JSON Lines file. Its first line names the embedding model its vectors
came from; then come the Collections, then one line per ready Source with its metadata,
speakers, Collection memberships, Transcript Segments and indexed chunks with their dense
vectors (float32, base64). Sparse vectors are left out: they are computed from the chunks'
text when imported. Media and failed Sources are not exported.

Importing embeds nothing, so a deployment without a GPU (the demo's Space) gets the archive
in seconds; it must then search with the same embedding model."""

import base64
import gzip
import json
import uuid
from array import array
from collections.abc import Generator, Sequence
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

import asyncpg

from echolens.chunk_index import ChunkIndex
from echolens.chunking import Chunk
from echolens.ingestion import ready_source_ids
from echolens.licensing import LicensePolicy, is_creative_commons

FORMAT = "echolens-archive"
VERSION = 1


class ArchiveImportError(Exception):
    """The bundle can't be imported here. The message says why."""


async def export_archive(
    pool: asyncpg.Pool, index: ChunkIndex, *, embedding_model: str, path: Path
) -> int:
    """Write the archive's ready Sources, and its Collections, to a bundle at `path`. The
    header names `embedding_model` as the vectors' model: the configured one, which is the
    index's unless the embedder was switched without `echolens reindex`. The number of
    Sources written."""
    collections = await pool.fetch(
        "SELECT id, name, created_at FROM collections ORDER BY created_at"
    )
    sources = [
        await pool.fetchrow("SELECT * FROM sources WHERE id = $1", source_id)
        for source_id in await ready_source_ids(pool)
    ]
    with gzip.open(path, "wt", encoding="utf-8") as out:
        _write(
            out,
            {
                "record": "header",
                "format": FORMAT,
                "version": VERSION,
                "embedding_model": embedding_model,
            },
        )
        for collection in collections:
            _write(out, {"record": "collection", **_jsonable(dict(collection))})
        for row in sources:
            assert row is not None
            source_id = row["id"]
            memberships = await pool.fetch(
                "SELECT collection_id, added_at FROM collection_sources WHERE source_id = $1 "
                "ORDER BY added_at",
                source_id,
            )
            segments = await pool.fetch(
                "SELECT start_seconds, end_seconds, text FROM transcript_segments "
                "WHERE source_id = $1 ORDER BY position",
                source_id,
            )
            chunks = await index.source_chunks(source_id)
            _write(
                out,
                {
                    "record": "source",
                    **_jsonable(dict(row)),
                    "collections": [_jsonable(dict(m)) for m in memberships],
                    "segments": [list(s.values()) for s in segments],
                    "chunks": [
                        {
                            "start_seconds": chunk.start_seconds,
                            "end_seconds": chunk.end_seconds,
                            "text": chunk.text,
                            "vector": _pack(vector),
                        }
                        for chunk, vector in chunks
                    ],
                },
            )
    return len(sources)


async def import_archive(
    pool: asyncpg.Pool,
    index: ChunkIndex,
    *,
    embedding_model: str,
    path: Path,
    license_policy: LicensePolicy = "warn",
) -> int:
    """Load a bundle into this deployment's archive and index, which must be empty, searched
    with the same `embedding_model` the bundle was. Under the `cc-only` policy, a bundle
    holding a video that isn't Creative Commons is refused. All of it or nothing is
    imported. The number of Sources imported."""
    records = _read(path)
    bundle_model = _header_model(path, next(records, None))
    if bundle_model != embedding_model:
        raise ArchiveImportError(
            f"The bundle's vectors come from {bundle_model}, but this EchoLens "
            f"embeds with {embedding_model}: configure that model, or re-embed the archive "
            "after importing it elsewhere (`echolens reindex`)."
        )
    imported = 0
    async with pool.acquire() as conn:
        if await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM sources) OR EXISTS (SELECT 1 FROM collections)"
        ):
            raise ArchiveImportError(
                "This archive isn't empty: a bundle is imported only into a new deployment."
            )
        await index.drop()
        # Around the commit too: if anything fails, the rows roll back and the index must
        # not keep their chunks.
        try:
            async with conn.transaction():
                for record in records:
                    if record["record"] == "collection":
                        await conn.execute(
                            "INSERT INTO collections (id, name, created_at) VALUES ($1, $2, $3)",
                            uuid.UUID(record["id"]),
                            record["name"],
                            datetime.fromisoformat(record["created_at"]),
                        )
                    elif record["record"] == "source":
                        _check_license(record, license_policy)
                        await _import_source(conn, index, record)
                        imported += 1
        except (KeyError, TypeError, ValueError) as exc:
            await index.drop()
            raise ArchiveImportError(f"{path} has an unreadable record: {exc!r}") from exc
        except BaseException:
            await index.drop()
            raise
    return imported


def _check_license(record: dict[str, Any], policy: LicensePolicy) -> None:
    if (
        policy == "cc-only"
        and record["kind"] == "youtube"
        and not is_creative_commons(record["license"])
    ):
        raise ArchiveImportError(
            f"The bundle holds “{record['title']}”, which isn't Creative Commons, and this "
            "EchoLens only serves Creative Commons videos (ECHOLENS_LICENSE_POLICY=cc-only)."
        )


async def _import_source(conn: Any, index: ChunkIndex, record: dict[str, Any]) -> None:
    source_id = uuid.UUID(record["id"])
    published_on = record["published_on"]
    await conn.execute(
        "INSERT INTO sources (id, kind, title, language, created_at, video_id, url, channel, "
        "description, published_on, duration_seconds, license, hosts, guests) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)",
        source_id,
        record["kind"],
        record["title"],
        record["language"],
        datetime.fromisoformat(record["created_at"]),
        record["video_id"],
        record["url"],
        record["channel"],
        record["description"],
        date.fromisoformat(published_on) if published_on else None,
        record["duration_seconds"],
        record["license"],
        record["hosts"],
        record["guests"],
    )
    # Ready, with nothing left to download or retry: its media was never exported.
    await conn.execute(
        "INSERT INTO ingestion_jobs (id, source_id, status, source_url) "
        "VALUES ($1, $2, 'ready', $3)",
        uuid.uuid4(),
        source_id,
        record["url"],
    )
    await conn.executemany(
        "INSERT INTO transcript_segments (source_id, position, start_seconds, end_seconds, "
        "text) VALUES ($1, $2, $3, $4, $5)",
        [
            (source_id, n, start, end, text)
            for n, (start, end, text) in enumerate(record["segments"])
        ],
    )
    await conn.executemany(
        "INSERT INTO collection_sources (collection_id, source_id, added_at) VALUES ($1, $2, $3)",
        [
            (uuid.UUID(m["collection_id"]), source_id, datetime.fromisoformat(m["added_at"]))
            for m in record["collections"]
        ],
    )
    chunks = [Chunk(c["start_seconds"], c["end_seconds"], c["text"]) for c in record["chunks"]]
    await index.replace_source(source_id, chunks, [_unpack(c["vector"]) for c in record["chunks"]])


def bundle_embedding_model(path: Path) -> str:
    """The embedding model a bundle's vectors come from, read from its header."""
    with closing(_read(path)) as records:
        return _header_model(path, next(records, None))


def _header_model(path: Path, header: dict[str, Any] | None) -> str:
    if header is None or header.get("record") != "header" or header.get("format") != FORMAT:
        raise ArchiveImportError(f"{path} isn't an EchoLens archive bundle.")
    if header.get("version") != VERSION:
        raise ArchiveImportError(
            f"{path} is a version {header.get('version')} bundle; this EchoLens reads "
            f"version {VERSION}."
        )
    model: str = header["embedding_model"]
    return model


def _write(out: Any, record: dict[str, Any]) -> None:
    out.write(json.dumps(record, ensure_ascii=False) + "\n")


def _read(path: Path) -> Generator[dict[str, Any]]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as lines:
            for line in lines:
                yield json.loads(line)
    except (OSError, EOFError, json.JSONDecodeError) as exc:
        raise ArchiveImportError(f"{path} can't be read: {exc}") from exc


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    """A database row as JSON values: ids and times as strings."""
    return {key: _json_value(value) for key, value in row.items()}


def _json_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _pack(vector: Sequence[float]) -> str:
    return base64.b64encode(array("f", vector).tobytes()).decode("ascii")


def _unpack(packed: str) -> list[float]:
    return array("f", base64.b64decode(packed)).tolist()
