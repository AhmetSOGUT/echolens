"""The chunk index: chunks and their vectors in Qdrant, searchable by similarity."""

import asyncio
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from qdrant_client import AsyncQdrantClient, models

from echolens.chunking import Chunk
from echolens.embedding import EmbeddingError

DENSE_VECTOR = "dense"  # named, so hybrid search (#18) can add a sparse vector beside it
_POINT_NAMESPACE = uuid.UUID("6f1c2a52-7d0e-4f9b-9a51-0e7c3f6d2b11")


@dataclass(frozen=True)
class ScoredChunk:
    source_id: uuid.UUID
    start_seconds: float
    end_seconds: float
    text: str
    score: float


class ChunkIndex:
    def __init__(self, *, url: str, collection: str) -> None:
        self._client = AsyncQdrantClient(url=url)
        self._collection = collection
        # Jobs indexing at once into an empty archive must not all create the collection.
        self._creating = asyncio.Lock()

    async def replace_source(
        self, source_id: uuid.UUID, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]
    ) -> None:
        """Make the index hold exactly these chunks for the Source (idempotent)."""
        if not chunks:
            await self.delete_source(source_id)
            return
        async with self._creating:
            await self._ensure_collection(dimension=len(vectors[0]))
        await self.delete_source(source_id)
        await self._client.upsert(
            self._collection,
            points=[
                models.PointStruct(
                    id=str(uuid.uuid5(_POINT_NAMESPACE, f"{source_id}:{position}")),
                    vector={DENSE_VECTOR: list(vector)},
                    payload={
                        "source_id": str(source_id),
                        "position": position,
                        "start_seconds": chunk.start_seconds,
                        "end_seconds": chunk.end_seconds,
                        "text": chunk.text,
                    },
                )
                for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
            ],
            wait=True,
        )

    async def delete_source(self, source_id: uuid.UUID) -> None:
        if not await self._client.collection_exists(self._collection):
            return
        await self._client.delete(
            self._collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="source_id", match=models.MatchValue(value=str(source_id))
                        )
                    ]
                )
            ),
            wait=True,
        )

    async def search(
        self,
        vector: Sequence[float],
        *,
        limit: int,
        source_ids: Collection[uuid.UUID] | None = None,
    ) -> list[ScoredChunk]:
        """The most similar chunks, best first, from the given Sources only, or from all of
        them when `source_ids` is None. Empty until something has been indexed."""
        if source_ids is not None and not source_ids:
            return []
        if not await self._client.collection_exists(self._collection):
            return []
        only_these = None
        if source_ids is not None:
            only_these = models.Filter(
                must=[
                    models.FieldCondition(
                        key="source_id",
                        match=models.MatchAny(any=[str(s) for s in source_ids]),
                    )
                ]
            )
        response = await self._client.query_points(
            self._collection,
            query=list(vector),
            using=DENSE_VECTOR,
            query_filter=only_these,
            limit=limit,
            with_payload=True,
        )
        hits = []
        for point in response.points:
            payload = point.payload or {}
            hits.append(
                ScoredChunk(
                    source_id=uuid.UUID(payload["source_id"]),
                    start_seconds=float(payload["start_seconds"]),
                    end_seconds=float(payload["end_seconds"]),
                    text=str(payload["text"]),
                    score=point.score,
                )
            )
        return hits

    async def close(self) -> None:
        await self._client.close()

    async def _ensure_collection(self, *, dimension: int) -> None:
        if await self._client.collection_exists(self._collection):
            info = await self._client.get_collection(self._collection)
            vectors = info.config.params.vectors
            existing = vectors.get(DENSE_VECTOR) if isinstance(vectors, dict) else None
            if existing is not None and existing.size != dimension:
                raise EmbeddingError(
                    f"The index holds {existing.size}-dimensional vectors but the embedding "
                    f"model produces {dimension}. Delete the Qdrant collection "
                    f"'{self._collection}' and re-ingest to switch models."
                )
            return
        await self._client.create_collection(
            self._collection,
            vectors_config={
                DENSE_VECTOR: models.VectorParams(size=dimension, distance=models.Distance.COSINE)
            },
        )
        await self._client.create_payload_index(
            self._collection, field_name="source_id", field_schema=models.PayloadSchemaType.KEYWORD
        )
