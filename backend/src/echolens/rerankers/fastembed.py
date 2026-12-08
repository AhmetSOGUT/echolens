"""Local reranking via fastembed's cross-encoders (ONNX Runtime, no PyTorch), e.g.
bge-reranker-v2-m3. Needs the `local` extra."""

import math
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio

from echolens.providers import ServedBy
from echolens.reranking import RerankingError


class FastEmbedReranker:
    """Loads the model on first use and keeps it in memory."""

    def __init__(self, *, model: str, cache_dir: Path | None = None) -> None:
        self.served_by = ServedBy("local", model)
        self._model_name = model
        self._cache_dir = cache_dir
        self._model: Any = None
        self._lock = threading.Lock()

    def load(self) -> Any:
        """The model, downloaded on first use."""
        with self._lock:
            if self._model is None:
                try:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder
                except ImportError as exc:
                    raise RerankingError(
                        "fastembed is not installed. Install the `local` extra, or set "
                        "ECHOLENS_RERANKER=none."
                    ) from exc
                try:
                    self._model = TextCrossEncoder(
                        self._model_name,
                        cache_dir=str(self._cache_dir) if self._cache_dir else None,
                    )
                except Exception as exc:  # download or ONNX load failures
                    raise RerankingError(
                        f"The reranking model {self._model_name} could not be loaded."
                    ) from exc
            return self._model

    def _rerank_sync(self, query: str, passages: Sequence[str]) -> list[float]:
        logits = self.load().rerank(query, list(passages))
        return [1 / (1 + math.exp(-float(logit))) for logit in logits]

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        return await anyio.to_thread.run_sync(self._rerank_sync, query, passages)
