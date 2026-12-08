"""Embeddings with Google's Gemini API (free tier, with a Google account's API key)."""

from collections.abc import Sequence

import httpx

from echolens.embedding import EmbeddingError
from echolens.providers import retry_after, with_reset_time

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_BATCH = 100  # texts per batchEmbedContents request


class GeminiEmbedder:
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake Gemini
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._transport = transport

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), MAX_BATCH):
            batch = texts[start : start + MAX_BATCH]
            vectors += await self._embed(batch, task="RETRIEVAL_DOCUMENT")
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        [vector] = await self._embed([text], task="RETRIEVAL_QUERY")
        return vector

    async def _embed(self, texts: Sequence[str], *, task: str) -> list[list[float]]:
        if not self._api_key:
            raise EmbeddingError("Gemini embeddings need an API key: set ECHOLENS_GEMINI_API_KEY.")
        model = f"models/{self._model}"
        request = {
            "requests": [
                {"model": model, "content": {"parts": [{"text": t}]}, "taskType": task}
                for t in texts
            ]
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(
                    f"{API_ROOT}/{self._model}:batchEmbedContents",
                    headers={"x-goog-api-key": self._api_key},
                    json=request,
                )
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"Could not reach Gemini: {type(exc).__name__}.") from exc
        if response.status_code == 429:
            raise EmbeddingError(
                with_reset_time(
                    "Gemini's rate limit or quota was reached.",
                    retry_after(response.headers.get("retry-after")),
                )
            )
        if response.status_code >= 400:
            raise EmbeddingError(f"Gemini could not embed (HTTP {response.status_code}).")
        try:
            vectors = [[float(v) for v in e["values"]] for e in response.json()["embeddings"]]
        except (ValueError, LookupError, TypeError) as exc:
            raise EmbeddingError("Gemini returned an unexpected response.") from exc
        if len(vectors) != len(texts):
            raise EmbeddingError("Gemini returned an unexpected response.")
        return vectors
