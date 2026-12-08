"""Retrieval: the chunks relevant to a query, as Ask and the evaluation search for them."""

import dataclasses
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from echolens.chunk_index import ChunkIndex, ScoredChunk
from echolens.config import Settings
from echolens.embedding import Embedder
from echolens.reranking import Reranker

RetrievalMode = Literal["dense", "hybrid"]


@dataclass(frozen=True)
class Retriever:
    """How chunks are retrieved: by meaning alone ("dense") or by meaning and exact terms
    ("hybrid"); at most `top_k`, none whose meaning scores below `min_score`. With a
    `reranker`, `candidates` are searched for, and the reranker keeps the `top_k` it scores
    best. Hybrid candidates are half by meaning and half by exact terms: fusion would rank a
    chunk found by exact terms alone below many found by meaning, cutting it before the
    reranker could judge it."""

    embedder: Embedder
    index: ChunkIndex
    top_k: int
    min_score: float
    mode: RetrievalMode = "hybrid"
    sparse_weight: float = 0.3
    reranker: Reranker | None = None
    candidates: int = 20

    @classmethod
    def configured(
        cls,
        settings: Settings,
        *,
        embedder: Embedder,
        index: ChunkIndex,
        reranker: Reranker | None,
    ) -> "Retriever":
        return cls(
            embedder=embedder,
            index=index,
            top_k=settings.ask_top_k,
            min_score=settings.ask_min_score,
            mode=settings.retrieval,
            sparse_weight=settings.sparse_weight,
            reranker=reranker,
            candidates=settings.rerank_candidates,
        )

    async def search(
        self, query: str, *, source_ids: set[uuid.UUID] | None = None
    ) -> list[ScoredChunk]:
        """The chunks most relevant to the query, best first; from the given Sources only, or
        from all when `source_ids` is None. With a reranker, these are its candidates: pass
        them to `rerank`."""
        limit = max(self.top_k, self.candidates) if self.reranker else self.top_k
        return await self.index.search(
            await self.embedder.embed_query(query),
            text=query if self.mode == "hybrid" else None,
            sparse_weight=self.sparse_weight,
            per_ranking=math.ceil(limit / 2) if self.reranker else None,
            limit=limit,
            min_score=self.min_score,
            source_ids=source_ids,
        )

    async def rerank(self, query: str, hits: Sequence[ScoredChunk]) -> list[ScoredChunk]:
        """The `top_k` of the hits the reranker scores best, best first, scored by it; the
        first `top_k` as they are without a reranker."""
        if self.reranker is None or not hits:
            return list(hits[: self.top_k])
        scores = await self.reranker.rerank(query, [hit.text for hit in hits])
        ranked = sorted(zip(scores, hits, strict=True), key=lambda pair: -pair[0])
        return [dataclasses.replace(hit, score=score) for score, hit in ranked[: self.top_k]]

    async def retrieve(
        self, query: str, *, source_ids: set[uuid.UUID] | None = None
    ) -> list[ScoredChunk]:
        """`search`, then `rerank`."""
        return await self.rerank(query, await self.search(query, source_ids=source_ids))
