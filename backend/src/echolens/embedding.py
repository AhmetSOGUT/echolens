"""The embedding capability: text in, dense vectors out."""

from collections.abc import Sequence
from typing import Protocol


class EmbeddingError(Exception):
    """Embedding failed for a reason worth showing to the user."""


class Embedder(Protocol):
    """Turns chunks and questions into vectors in one shared space (cosine similarity)."""

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...
