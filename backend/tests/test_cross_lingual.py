"""Asking in one language about Sources in another: the answer is in the question's language,
and each Citation shows the original quote with its translation."""

import httpx

from tests.conftest import WorkerRunner
from tests.fakes import SEARCH_TALK, FakeTranscriber

# Shares no word with the English talk: only a multilingual embedder can match them.
TURKISH_QUESTION = "Gömmeler nerede saklanıyor?"


async def _ingest_english_talk(client: httpx.AsyncClient, run_worker: WorkerRunner) -> None:
    await client.post("/sources", files={"file": ("search-talk.mp3", b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))


async def test_a_turkish_question_over_an_english_source_is_answered_in_turkish_with_translated_quotes(  # noqa: E501
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest_english_talk(client, run_worker)

    body = (await client.post("/ask", json={"question": TURKISH_QUESTION})).json()

    assert body["found"] is True
    assert body["answer"].startswith("Arşive göre")  # the fake LLM's Turkish answer
    [citation] = body["citations"]
    assert "Qdrant keeps those embeddings in collections." in citation["quote"]
    assert citation["translated_quote"].startswith("(Türkçe)")
    assert "Qdrant keeps those embeddings in collections." in citation["translated_quote"]


async def test_a_question_in_the_sources_language_gets_quotes_without_translation(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest_english_talk(client, run_worker)

    body = (await client.post("/ask", json={"question": "Where are embeddings kept?"})).json()

    [citation] = body["citations"]
    assert "Qdrant keeps those embeddings in collections." in citation["quote"]
    assert citation["translated_quote"] is None
