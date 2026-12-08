"""The Gemini embedder against a fake Gemini API (no network)."""

import json

import httpx
import pytest

from echolens.config import Settings
from echolens.embedders import build_embedder
from echolens.embedders.gemini import GeminiEmbedder
from echolens.embedding import EmbeddingError


class FakeGemini:
    """Embeds each text as [its length, its batch's number], and keeps the requests."""

    def __init__(self, *, status_code: int = 200, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        embeddings = [
            {"values": [float(len(r["content"]["parts"][0]["text"])), float(len(self.requests))]}
            for r in body["requests"]
        ]
        return httpx.Response(
            self.status_code, headers=self.headers, json={"embeddings": embeddings}
        )


def _embedder(gemini: FakeGemini, *, api_key: str | None = "test-key") -> GeminiEmbedder:
    return GeminiEmbedder(
        api_key=api_key, model="gemini-embedding-001", transport=httpx.MockTransport(gemini.handle)
    )


async def test_documents_are_embedded_in_batches_in_their_order() -> None:
    gemini = FakeGemini()
    texts = ["x" * n for n in range(1, 151)]

    vectors = await _embedder(gemini).embed_documents(texts)

    assert [v[0] for v in vectors] == [float(n) for n in range(1, 151)]
    assert [v[1] for v in vectors] == [1.0] * 100 + [2.0] * 50  # at most 100 per request
    first = json.loads(gemini.requests[0].content)["requests"][0]
    assert first["taskType"] == "RETRIEVAL_DOCUMENT"
    assert first["model"] == "models/gemini-embedding-001"
    assert gemini.requests[0].headers["x-goog-api-key"] == "test-key"
    assert str(gemini.requests[0].url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-embedding-001:batchEmbedContents"
    )


async def test_a_question_is_embedded_as_a_retrieval_query() -> None:
    gemini = FakeGemini()

    vector = await _embedder(gemini).embed_query("Where?")

    assert vector == [6.0, 1.0]
    [request] = json.loads(gemini.requests[0].content)["requests"]
    assert request["taskType"] == "RETRIEVAL_QUERY"


async def test_without_an_api_key_embedding_fails_naming_the_setting() -> None:
    with pytest.raises(EmbeddingError, match="ECHOLENS_GEMINI_API_KEY"):
        await _embedder(FakeGemini(), api_key=None).embed_query("Where?")


async def test_a_rate_limit_fails_saying_when_it_resets() -> None:
    gemini = FakeGemini(status_code=429, headers={"retry-after": "60"})

    with pytest.raises(EmbeddingError, match=r"rate limit or quota.*1 minute"):
        await _embedder(gemini).embed_documents(["text"])


def test_the_embedder_setting_selects_gemini() -> None:
    settings = Settings(embedder="gemini", gemini_api_key="k")

    assert isinstance(build_embedder(settings), GeminiEmbedder)
