"""Hybrid search: exact terms (names, acronyms, version numbers) are found as well as meaning,
by fusing dense and sparse (BM25-style) results, then reranking them."""

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from qdrant_client import AsyncQdrantClient, models

from echolens import db
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.embedding import EmbeddingError
from echolens.ingestion import reindex
from echolens.reranking import RerankingError
from echolens.transcription import Transcript, TranscriptSegment
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import FakeEmbedder, FakeGenerator, FakeReranker, FakeTranscriber

# The release opens the talk (its first chunk); later chunks share words with the question,
# but not its version number.
RELEASE_TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(i * 15.0, (i + 1) * 15.0, text)
        for i, text in enumerate(
            [
                "Version 1.20 ships the faster engine.",
                "Thanks for listening so far.",
                "Let us take a short break.",
                "Welcome back everyone.",
                "Nothing changed in the old office.",
                "See you next week.",
            ]
        )
    ],
)
QUESTION = "What changed in 1.20?"
RELEASE = "Version 1.20 ships the faster engine."


async def _passages_for(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> list[str]:
    """The passages the answer is generated from, for QUESTION."""
    embedder = FakeEmbedder(blind_to_numbers=True)
    generator = FakeGenerator()
    async with make_client(settings, embedder=embedder, generator=generator) as client:
        await client.post("/sources", files={"file": ("release.mp3", b"ID3", "audio/mpeg")})
        await run_worker(FakeTranscriber(transcript=RELEASE_TALK), embedder=embedder)

        response = await client.post("/ask", json={"question": QUESTION})

    assert response.status_code == 200
    [(_, passages)] = generator.calls
    return [p.text for p in passages]


async def test_hybrid_search_finds_an_exact_term_the_embedding_model_misses(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    passages = await _passages_for(settings, make_client, run_worker)

    assert any(RELEASE in p for p in passages)


async def test_dense_only_search_misses_it(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    dense = settings.model_copy(update={"retrieval": "dense"})

    passages = await _passages_for(dense, make_client, run_worker)

    assert passages and not any(RELEASE in p for p in passages)


async def test_hybrid_search_still_ignores_questions_the_archive_shares_no_words_with(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await client.post("/sources", files={"file": ("release.mp3", b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=RELEASE_TALK))

    body = (await client.post("/ask", json={"question": "Baklava recipe?"})).json()

    assert body["found"] is False


async def _ask_reranked(
    settings: Settings,
    make_client: ClientFactory,
    run_worker: WorkerRunner,
    reranker: FakeReranker,
    tracer_provider: TracerProvider | None = None,
) -> tuple[httpx.Response, FakeGenerator]:
    generator = FakeGenerator()
    async with make_client(
        settings, generator=generator, reranker=reranker, tracer_provider=tracer_provider
    ) as client:
        await client.post("/sources", files={"file": ("release.mp3", b"ID3", "audio/mpeg")})
        await run_worker(FakeTranscriber(transcript=RELEASE_TALK))
        response = await client.post("/ask", json={"question": QUESTION})
    return response, generator


@pytest.mark.parametrize("preferred", [RELEASE, "Nothing changed in the old office."])
async def test_the_reranker_picks_the_best_of_more_candidates_than_are_answered_from(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner, preferred: str
) -> None:
    reranker = FakeReranker(prefers=preferred)
    one_passage = settings.model_copy(update={"ask_top_k": 1})

    response, generator = await _ask_reranked(one_passage, make_client, run_worker, reranker)

    [(_, candidates)] = reranker.calls
    assert len(candidates) > 1  # more candidates than the one answered from
    [(_, [passage])] = generator.calls
    assert preferred in passage.text
    [citation] = response.json()["citations"]
    assert citation["score"] == 0.9  # the reranker's relevance score


async def test_reranking_is_traced_as_its_own_stage_with_its_provider(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))

    await _ask_reranked(
        settings, make_client, run_worker, FakeReranker(provider="local"), tracer_provider
    )

    spans = {span.name: span for span in exporter.get_finished_spans()}
    rerank = spans["rerank"]
    assert rerank.parent is not None and rerank.parent.span_id == spans["ask"].context.span_id
    assert rerank.attributes is not None
    assert rerank.attributes["echolens.provider"] == "local"


async def test_reranking_failures_are_reported_as_unavailable(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    failing = FakeReranker(error=RerankingError("The reranking model could not be loaded."))

    response, generator = await _ask_reranked(settings, make_client, run_worker, failing)

    assert response.status_code == 503
    assert response.json()["detail"] == "The reranking model could not be loaded."
    assert generator.calls == []


async def test_an_archive_indexed_before_hybrid_search_is_searched_by_meaning_until_reindexed(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    # The collection as EchoLens created it before hybrid search: dense vectors only.
    qdrant = AsyncQdrantClient(url=settings.qdrant_url)
    try:
        await qdrant.create_collection(
            settings.qdrant_collection,
            vectors_config={
                "dense": models.VectorParams(
                    size=FakeEmbedder.DIMENSION, distance=models.Distance.COSINE
                )
            },
        )
    finally:
        await qdrant.close()
    embedder = FakeEmbedder(blind_to_numbers=True)
    generator = FakeGenerator()
    async with make_client(settings, embedder=embedder, generator=generator) as client:
        await client.post("/sources", files={"file": ("release.mp3", b"ID3", "audio/mpeg")})
        await run_worker(FakeTranscriber(transcript=RELEASE_TALK), embedder=embedder)

        before = await client.post("/ask", json={"question": QUESTION})
        pool = await db.create_pool(settings.database_url)
        index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
        try:
            reindexed = await reindex(pool, index, embedder)
        finally:
            await index.close()
            await pool.close()
        after = await client.post("/ask", json={"question": QUESTION})

    assert before.status_code == after.status_code == 200
    assert reindexed == 1
    [(_, by_meaning), (_, hybrid)] = generator.calls
    assert not any(RELEASE in p.text for p in by_meaning)
    assert any(RELEASE in p.text for p in hybrid)


async def test_the_reranker_sees_exact_term_hits_even_when_meaning_fills_its_candidates(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    # Every chunk passes the meaning threshold, and there are more of them than candidates.
    crowded = settings.model_copy(
        update={"ask_min_score": 0.0, "ask_top_k": 1, "rerank_candidates": 2}
    )
    reranker = FakeReranker(prefers=RELEASE)
    embedder = FakeEmbedder(blind_to_numbers=True)
    async with make_client(crowded, embedder=embedder, reranker=reranker) as client:
        await client.post("/sources", files={"file": ("release.mp3", b"ID3", "audio/mpeg")})
        await run_worker(FakeTranscriber(transcript=RELEASE_TALK), embedder=embedder)
        await client.post("/ask", json={"question": QUESTION})

    [(_, candidates)] = reranker.calls
    assert len(candidates) == 2
    assert any(RELEASE in c for c in candidates)


async def test_reindexing_leaves_out_sources_whose_ingestion_failed(
    settings: Settings, client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await client.post("/sources", files={"file": ("release.mp3", b"ID3", "audio/mpeg")})
    # Transcribed, then failed while indexing: its Transcript Segments are stored.
    await run_worker(
        FakeTranscriber(transcript=RELEASE_TALK),
        embedder=FakeEmbedder(error=EmbeddingError("The embedding model could not be loaded.")),
    )
    pool = await db.create_pool(settings.database_url)
    index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
    try:
        reindexed = await reindex(pool, index, FakeEmbedder())
    finally:
        await index.close()
        await pool.close()

    body = (await client.post("/ask", json={"question": QUESTION})).json()

    assert reindexed == 0
    assert body["found"] is False  # still failed, so not searchable until retried
