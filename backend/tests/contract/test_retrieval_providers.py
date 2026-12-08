"""Contract tests against the real embedding and generation providers.

Opt-in (`uv run pytest -m contract`): bge-m3 is a 2.2 GB download; Groq spends free-tier quota.
"""

import os

import pytest

from echolens.config import Settings
from echolens.embedders.fastembed import FastEmbedEmbedder
from echolens.generation import AnswerReader, CitableChunk, GeneratedAnswer
from echolens.generators.groq import GroqAnswerGenerator

pytestmark = pytest.mark.contract

PASSAGES = [
    "Retrieval augmented generation grounds answers in your own documents.",
    "The weather in Istanbul was rainy all week.",
    "Kubernetes 1.30 removed the in-tree cloud providers.",
]


async def test_bge_m3_matches_a_turkish_question_to_the_english_passage() -> None:
    embedder = FastEmbedEmbedder(model="BAAI/bge-m3", cache_dir=Settings().model_cache_dir)

    vectors = await embedder.embed_documents(PASSAGES)
    query = await embedder.embed_query("RAG cevapları neye dayandırır?")  # noqa: RUF001

    scores = [sum(q * d for q, d in zip(query, doc, strict=True)) for doc in vectors]
    assert len(query) == 1024
    assert scores.index(max(scores)) == 0
    assert scores[0] >= Settings().ask_min_score > max(scores[1:])


@pytest.mark.skipif(not os.environ.get("ECHOLENS_GROQ_API_KEY"), reason="needs a Groq API key")
async def test_groq_answers_from_the_passages_with_citations_or_reports_not_found() -> None:
    generator = GroqAnswerGenerator(
        api_key=os.environ["ECHOLENS_GROQ_API_KEY"], model=Settings().generator_model
    )
    chunks = [
        CitableChunk(i, "talk.mp3", i * 10.0, i * 10.0 + 10, text)
        for i, text in enumerate(PASSAGES, 1)
    ]

    async def answer(question: str) -> GeneratedAnswer:
        reader = AnswerReader(chunks)
        async for piece in generator.stream(question, chunks):
            reader.feed(piece)
        return reader.finish()

    grounded = await answer("What does retrieval augmented generation do?")
    unanswerable = await answer("Who won the 2018 World Cup?")

    assert grounded.found and grounded.cited == [1]
    assert "[1]" in grounded.text
    assert not unanswerable.found
