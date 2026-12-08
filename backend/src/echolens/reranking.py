"""The reranking capability: a cross-encoder reads the query with each candidate passage and
scores how well the passage answers it, which ranks better than comparing vectors."""

from collections.abc import Sequence
from typing import Protocol

from echolens.providers import ServedBy


class RerankingError(Exception):
    """Reranking failed for a reason worth showing to the user."""


class Reranker(Protocol):
    @property
    def served_by(self) -> ServedBy: ...

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]:
        """Each passage's relevance to the query, from 0 to 1, in the passages' order."""
        ...
