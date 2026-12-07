import httpx

from echolens.config import Settings
from echolens.embedding import EmbeddingError
from echolens.generation import GenerationError
from echolens.transcription import Transcript, TranscriptSegment
from tests.conftest import ClientFactory, FakeEmbedder, FakeGenerator, FakeTranscriber, WorkerRunner

# A three-minute talk, one sentence every 15 seconds.
SENTENCES = [
    "Welcome back to the show.",
    "Our guest today builds search engines.",
    "We start with a quick history of databases.",
    "Relational systems ruled for decades.",
    "Then came document stores and key value stores.",
    "Machine learning changed what search means.",
    "Text is now turned into vectors.",
    "Similar meanings end up close together.",
    "That is the idea behind semantic search.",
    "Qdrant keeps those embeddings in collections.",
    "Each point carries a payload with metadata.",
    "Thanks for listening, see you next week.",
]
TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(i * 15.0, (i + 1) * 15.0, text) for i, text in enumerate(SENTENCES)
    ],
)
QDRANT_SENTENCE_START, QDRANT_SENTENCE_END = 135.0, 150.0


async def _ingest_talk(client: httpx.AsyncClient, run_worker: WorkerRunner) -> str:
    started = (
        await client.post("/sources", files={"file": ("search-talk.mp3", b"ID3", "audio/mpeg")})
    ).json()
    await run_worker(FakeTranscriber(transcript=TALK))
    source = (await client.get(f"/sources/{started['source']['id']}")).json()
    assert source["status"] == "ready"
    return str(source["id"])


async def test_asking_returns_an_answer_with_timestamped_citations(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = await _ingest_talk(client, run_worker)

    response = await client.post("/ask", json={"question": "Where does Qdrant keep embeddings?"})

    assert response.status_code == 200
    body = response.json()
    assert body["found"] is True
    [citation] = body["citations"]
    assert f"[{citation['number']}]" in body["answer"]
    assert citation["source_id"] == source_id
    assert citation["source_title"] == "search-talk.mp3"
    assert "Qdrant keeps those embeddings in collections." in citation["quote"]
    # The cited chunk spans the moment the sentence was said, on segment boundaries.
    assert citation["start_seconds"] <= QDRANT_SENTENCE_START
    assert citation["end_seconds"] >= QDRANT_SENTENCE_END
    assert citation["start_seconds"] % 15 == 0 and citation["end_seconds"] % 15 == 0
    assert citation["score"] > 0


async def test_long_recordings_are_cited_at_the_relevant_moment_not_as_a_whole(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest_talk(client, run_worker)

    body = (
        await client.post("/ask", json={"question": "Where does Qdrant keep embeddings?"})
    ).json()

    [citation] = body["citations"]
    assert citation["end_seconds"] - citation["start_seconds"] <= 90
    assert "Welcome back to the show." not in citation["quote"]


async def test_a_question_the_archive_cannot_answer_is_reported_as_not_found(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        await _ingest_talk(client, run_worker)

        body = (await client.post("/ask", json={"question": "Baklava recipe?"})).json()

    assert body == {
        "found": False,
        "answer": "I couldn't find an answer to that in the archive.",
        "citations": [],
    }
    assert generator.calls == []  # nothing relevant was retrieved, so the LLM isn't asked


async def test_an_answer_the_evidence_does_not_support_is_reported_as_not_found(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    async with make_client(settings, generator=FakeGenerator(found=False)) as client:
        await _ingest_talk(client, run_worker)

        body = (
            await client.post("/ask", json={"question": "How many collections does Qdrant allow?"})
        ).json()

    assert body["found"] is False
    assert body["answer"] == "I couldn't find an answer to that in the archive."
    assert body["citations"] == []


async def test_an_empty_archive_answers_nothing(client: httpx.AsyncClient) -> None:
    body = (await client.post("/ask", json={"question": "What is semantic search?"})).json()

    assert body["found"] is False
    assert body["citations"] == []


async def test_blank_questions_are_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/ask", json={"question": "   "})

    assert response.status_code == 422


async def test_generation_failures_are_reported_as_unavailable(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    failing = FakeGenerator(error=GenerationError("Groq's rate limit was reached."))
    async with make_client(settings, generator=failing) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post(
            "/ask", json={"question": "Where does Qdrant keep embeddings?"}
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Groq's rate limit was reached."


class FailingEmbedder(FakeEmbedder):
    async def embed_documents(self, texts: object) -> list[list[float]]:
        raise EmbeddingError("The embedding model could not be loaded.")


async def test_indexing_failures_end_the_job_as_failed_with_a_readable_error(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()

    await run_worker(FakeTranscriber(transcript=TALK), embedder=FailingEmbedder())

    job = (await client.get(f"/jobs/{started['job']['id']}")).json()
    assert job["status"] == "failed"
    assert job["error"] == "The embedding model could not be loaded."
