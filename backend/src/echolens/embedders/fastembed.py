"""Local embeddings via fastembed (ONNX Runtime, no PyTorch). Needs the `local` extra."""

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio

from echolens.embedding import EmbeddingError

# fastembed doesn't ship bge-m3; the model repository publishes an ONNX export we register.
_CUSTOM_MODELS: dict[str, dict[str, Any]] = {
    "BAAI/bge-m3": {
        "dim": 1024,
        "model_file": "onnx/model.onnx",
        "additional_files": ["onnx/model.onnx_data"],
    },
}
_registered: set[str] = set()
_registry_lock = threading.Lock()


def _register(model: str) -> None:
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    with _registry_lock:
        spec = _CUSTOM_MODELS.get(model)
        if spec is None or model in _registered:
            return
        TextEmbedding.add_custom_model(
            model=model,
            pooling=PoolingType.CLS,
            normalization=True,
            sources=ModelSource(hf=model),
            **spec,
        )
        _registered.add(model)


class FastEmbedEmbedder:
    """Loads the model on first use and keeps it in memory."""

    def __init__(self, *, model: str, cache_dir: Path | None = None) -> None:
        self._model_name = model
        self._cache_dir = cache_dir
        self._model: Any = None
        self._lock = threading.Lock()

    def load(self) -> Any:
        """The model, downloaded on first use."""
        with self._lock:
            if self._model is None:
                try:
                    from fastembed import TextEmbedding
                except ImportError as exc:
                    raise EmbeddingError(
                        "fastembed is not installed. Install the `local` extra."
                    ) from exc
                _register(self._model_name)
                try:
                    self._model = TextEmbedding(
                        self._model_name,
                        cache_dir=str(self._cache_dir) if self._cache_dir else None,
                    )
                except Exception as exc:  # download or ONNX load failures
                    raise EmbeddingError(
                        f"The embedding model {self._model_name} could not be loaded."
                    ) from exc
            return self._model

    def _embed_sync(self, texts: Sequence[str]) -> list[list[float]]:
        model = self.load()
        return [vector.tolist() for vector in model.embed(list(texts))]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return await anyio.to_thread.run_sync(self._embed_sync, texts)

    async def embed_query(self, text: str) -> list[float]:
        [vector] = await anyio.to_thread.run_sync(self._embed_sync, [text])
        return vector
