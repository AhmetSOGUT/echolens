"""The chunk index: chunks and their vectors in Qdrant, searchable by similarity."""

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import anyio.to_thread
from qdrant_client import AsyncQdrantClient, models

from echolens import lexical
from echolens.chunking import Chunk
from echolens.embedding import EmbeddingError

DENSE_VECTOR = "dense"
SPARSE_VECTOR = "sparse"  # BM25-style term weights (see `lexical`)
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
        # Whether the collection has sparse vectors; one created before hybrid search
        # doesn't, until `echolens reindex` rebuilds it. Only True is remembered: a rebuilt
        # collection gains them while this runs.
        self._sparse_known = False

    @classmethod
    async def open(cls, *, url: str, collection: str) -> "ChunkIndex":
        """A ChunkIndex built in a thread, for code already serving requests or jobs: building
        its Qdrant client blocks for a few hundred milliseconds (its HTTP clients load TLS
        certificates), which would stall the event loop meanwhile."""
        return await anyio.to_thread.run_sync(lambda: cls(url=url, collection=collection))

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
        sparse = await self._has_sparse_vectors()
        await self._client.upsert(
            self._collection,
            points=[
                models.PointStruct(
                    id=str(uuid.uuid5(_POINT_NAMESPACE, f"{source_id}:{position}")),
                    vector=_vectors(chunk, vector, sparse=sparse),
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

    async def source_chunks(self, source_id: uuid.UUID) -> list[tuple[Chunk, list[float]]]:
        """The Source's indexed chunks with their dense vectors, in transcript order; empty
        when it has none."""
        if not await self._client.collection_exists(self._collection):
            return []
        found: list[tuple[int, Chunk, list[float]]] = []
        offset: models.ExtendedPointId | None = None
        while True:
            points, offset = await self._client.scroll(
                self._collection,
                scroll_filter=_of_source(source_id),
                limit=256,
                offset=offset,
                with_payload=True,
                with_vectors=[DENSE_VECTOR],
            )
            for point in points:
                payload = point.payload or {}
                vectors = point.vector
                assert isinstance(vectors, dict)
                dense = vectors[DENSE_VECTOR]
                assert isinstance(dense, list)
                found.append(
                    (
                        int(payload["position"]),
                        Chunk(
                            start_seconds=float(payload["start_seconds"]),
                            end_seconds=float(payload["end_seconds"]),
                            text=str(payload["text"]),
                        ),
                        [float(v) for v in dense],  # type: ignore[arg-type]
                    )
                )
            if offset is None:
                break
        return [(chunk, vector) for _, chunk, vector in sorted(found, key=lambda f: f[0])]

    async def delete_source(self, source_id: uuid.UUID) -> None:
        if not await self._client.collection_exists(self._collection):
            return
        await self._client.delete(
            self._collection,
            points_selector=models.FilterSelector(filter=_of_source(source_id)),
            wait=True,
        )

    async def search(
        self,
        vector: Sequence[float],
        *,
        limit: int,
        min_score: float,
        text: str | None = None,
        sparse_weight: float = 1.0,
        per_ranking: int | None = None,
        source_ids: set[uuid.UUID] | None = None,
    ) -> list[ScoredChunk]:
        """The chunks most relevant to a query, best first, from the given Sources only, or
        from all of them when `source_ids` is None. Empty until something has been indexed.

        Dense search ranks by the query `vector`'s cosine similarity, leaving out chunks
        below `min_score`. With the query's `text`, search is hybrid: chunks sharing its
        terms are ranked too (BM25), and both rankings are fused with Reciprocal Rank Fusion,
        the exact-term ranking weighted by `sparse_weight` (the meaning ranking's is 1);
        a hit's score is then its fused score. Each ranking contributes its best
        `per_ranking` (by default `limit`) chunks to the fusion. A collection without sparse
        vectors is searched dense only."""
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
        if text is not None and await self._has_sparse_vectors():
            response = await self._client.query_points(
                self._collection,
                prefetch=[
                    models.Prefetch(
                        query=list(vector),
                        using=DENSE_VECTOR,
                        filter=only_these,
                        score_threshold=min_score,
                        limit=per_ranking or limit,
                    ),
                    models.Prefetch(
                        query=_sparse(lexical.query_vector(text)),
                        using=SPARSE_VECTOR,
                        filter=only_these,
                        limit=per_ranking or limit,
                    ),
                ],
                query=models.RrfQuery(rrf=models.Rrf(weights=[1.0, sparse_weight])),
                query_filter=only_these,
                limit=limit,
                with_payload=True,
            )
        else:
            response = await self._client.query_points(
                self._collection,
                query=list(vector),
                using=DENSE_VECTOR,
                query_filter=only_these,
                score_threshold=min_score,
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

    async def drop(self) -> None:
        """Delete the whole index; the next `replace_source` creates it anew."""
        if await self._client.collection_exists(self._collection):
            await self._client.delete_collection(self._collection)
        self._sparse_known = False

    async def _has_sparse_vectors(self) -> bool:
        if not self._sparse_known:
            info = await self._client.get_collection(self._collection)
            self._sparse_known = SPARSE_VECTOR in (info.config.params.sparse_vectors or {})
        return self._sparse_known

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
                    f"model produces {dimension}. Run `echolens reindex` to re-embed the "
                    "archive with it."
                )
            return
        await self._client.create_collection(
            self._collection,
            vectors_config={
                DENSE_VECTOR: models.VectorParams(size=dimension, distance=models.Distance.COSINE)
            },
            sparse_vectors_config={
                # Qdrant weighs each term by its IDF across the collection at search time.
                SPARSE_VECTOR: models.SparseVectorParams(modifier=models.Modifier.IDF)
            },
        )
        await self._client.create_payload_index(
            self._collection, field_name="source_id", field_schema=models.PayloadSchemaType.KEYWORD
        )


def _of_source(source_id: uuid.UUID) -> models.Filter:
    return models.Filter(
        must=[models.FieldCondition(key="source_id", match=models.MatchValue(value=str(source_id)))]
    )


def _sparse(weights: dict[int, float]) -> models.SparseVector:
    return models.SparseVector(indices=list(weights), values=list(weights.values()))


def _vectors(chunk: Chunk, dense: Sequence[float], *, sparse: bool) -> dict[str, models.Vector]:
    vectors: dict[str, models.Vector] = {DENSE_VECTOR: list(dense)}
    if sparse:
        vectors[SPARSE_VECTOR] = _sparse(lexical.document_vector(chunk.text))
    return vectors
