"""Contract tests against the real embedding and generation providers.

Opt-in (`uv run pytest -m contract`): bge-m3 is a 2.2 GB download; Groq, Gemini and OpenRouter
spend free-tier quota, and run only when their API key is set.
"""

import os

import pytest

from echolens.config import Settings
from echolens.embedders.fastembed import FastEmbedEmbedder
from echolens.embedders.gemini import GeminiEmbedder
from echolens.generation import AnswerReader, CitableChunk, GeneratedAnswer
from echolens.generators.chat import (
    GEMINI,
    GROQ,
    OPENROUTER,
    ChatAnswerGenerator,
    ChatApi,
    ChatClient,
)

pytestmark = pytest.mark.contract

PASSAGES = [
    "Retrieval augmented generation grounds answers in your own documents.",
    "The weather in Istanbul was rainy all week.",
    "Kubernetes 1.30 removed the in-tree cloud providers.",
]


async def test_bge_m3_matches_a_turkish_question_to_the_english_passage() -> None:
    embedder = FastEmbedEmbedder(model="BAAI/bge-m3", cache_dir=Settings().model_cache_dir)

    vectors = await embedder.embed_documents(PASSAGES)
    query = await embedder.embed_query("RAG cevapları neye dayandırır?")

    scores = [sum(q * d for q, d in zip(query, doc, strict=True)) for doc in vectors]
    assert len(query) == 1024
    assert scores.index(max(scores)) == 0
    assert scores[0] >= Settings().ask_min_score > max(scores[1:])


def _models() -> dict[str, str]:
    settings = Settings()
    return {
        "groq": settings.groq_model,
        "gemini": settings.gemini_model,
        "openrouter": settings.openrouter_model,
    }


@pytest.mark.parametrize("api", [GROQ, GEMINI, OPENROUTER], ids=lambda api: api.name)
async def test_each_chat_provider_answers_from_the_passages_with_citations_or_not_found(
    api: ChatApi,
) -> None:
    api_key = os.environ.get(api.key_variable)
    if not api_key:
        pytest.skip(f"needs {api.key_variable}")
    generator = ChatAnswerGenerator(ChatClient(api, api_key=api_key, model=_models()[api.name]))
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


@pytest.mark.skipif(
    not os.environ.get("ECHOLENS_GEMINI_API_KEY"), reason="needs ECHOLENS_GEMINI_API_KEY"
)
async def test_gemini_embeddings_match_a_turkish_question_to_the_english_passage() -> None:
    embedder = GeminiEmbedder(
        api_key=os.environ["ECHOLENS_GEMINI_API_KEY"], model=Settings().gemini_embedding_model
    )

    vectors = await embedder.embed_documents(PASSAGES)
    query = await embedder.embed_query("RAG cevapları neye dayandırır?")

    def cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        return float(dot / (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5))

    scores = [cosine(query, doc) for doc in vectors]
    assert scores.index(max(scores)) == 0
