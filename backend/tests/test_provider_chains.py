"""Provider chains: when a provider hits its rate limit or quota, or isn't set up, the next
provider in the capability's chain takes over, and the Ask response says which one served."""

import json

import httpx

from echolens.config import Settings
from echolens.generation import GenerationUnavailable
from echolens.speakers import SpeakerExtractionUnavailable, Speakers
from echolens.transcription import TranscriptionUnavailable
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import (
    SEARCH_TALK,
    FakeGenerator,
    FakeQueryRewriter,
    FakeSpeakerExtractor,
    FakeTranscriber,
)

QUESTION = {"question": "Where does Qdrant keep embeddings?"}


def _rate_limited(provider: str, retry_after_seconds: float | None = None) -> FakeGenerator:
    return FakeGenerator(
        provider=provider,
        error=GenerationUnavailable(
            f"{provider}'s rate limit was reached.", retry_after_seconds=retry_after_seconds
        ),
    )


async def _ingest_talk(client: httpx.AsyncClient, run_worker: WorkerRunner) -> None:
    await client.post("/sources", files={"file": ("search-talk.mp3", b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))


async def test_a_rate_limited_answer_provider_hands_the_question_to_the_next_one(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generators = [_rate_limited("groq"), FakeGenerator(provider="gemini", model="flash-lite")]
    async with make_client(settings, generators=generators) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post("/ask", json=QUESTION)

    assert response.status_code == 200
    body = response.json()
    assert body["found"] is True
    assert body["served_by"] == {"provider": "gemini", "model": "flash-lite"}


async def test_when_every_answer_provider_is_unavailable_the_error_says_why_and_when(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generators = [
        _rate_limited("groq", retry_after_seconds=170),
        FakeGenerator(
            provider="gemini",
            error=GenerationUnavailable("Gemini needs an API key: set ECHOLENS_GEMINI_API_KEY."),
        ),
    ]
    async with make_client(settings, generators=generators) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post("/ask", json=QUESTION)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Every answer provider is unavailable right now. "
        "groq: groq's rate limit was reached. It resets in 3 minutes. "
        "gemini: Gemini needs an API key: set ECHOLENS_GEMINI_API_KEY."
    )


async def test_the_streamed_answer_says_which_provider_served_it(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generators = [_rate_limited("groq"), FakeGenerator(provider="openrouter", model="free")]
    async with make_client(settings, generators=generators) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post("/ask", json=QUESTION, headers={"Accept": "text/event-stream"})

    [answer] = [
        json.loads(event.split("data: ", 1)[1])
        for event in response.text.split("\n\n")
        if event.startswith("event: answer")
    ]
    assert answer["served_by"] == {"provider": "openrouter", "model": "free"}


async def test_a_provider_failing_after_its_answer_started_is_not_replaced(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    """Its words were already shown; another provider's answer would not continue them."""
    flaky = FakeGenerator(
        provider="groq", error=GenerationUnavailable("Groq's quota ran out."), error_after=2
    )
    fallback = FakeGenerator(provider="gemini")
    async with make_client(settings, generators=[flaky, fallback]) as client:
        await _ingest_talk(client, run_worker)

        response = await client.post("/ask", json=QUESTION)

    assert response.status_code == 503
    assert fallback.calls == []


async def test_a_follow_up_is_rewritten_by_the_next_provider_when_the_first_is_unavailable(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    rewriters = [
        FakeQueryRewriter(provider="groq", error=GenerationUnavailable("rate limited")),
        FakeQueryRewriter(provider="gemini"),
    ]
    async with make_client(settings, rewriters=rewriters) as client:
        await _ingest_talk(client, run_worker)

        body = (
            await client.post(
                "/ask",
                json={
                    "question": "And where are they kept?",
                    "history": [
                        {"question": "What does Qdrant keep?", "answer": "Embeddings [1]."}
                    ],
                },
            )
        ).json()

    assert body["rewritten_query"] == "And where are they kept? (What does Qdrant keep?)"
    assert body["found"] is True


async def test_a_rate_limited_transcriber_hands_the_recording_to_the_next_one(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    groq = FakeTranscriber(
        provider="groq", error=TranscriptionUnavailable("Groq's rate limit was reached.")
    )
    local = FakeTranscriber(transcript=SEARCH_TALK, provider="faster-whisper")
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()

    await run_worker([groq, local])

    source = (await client.get(f"/sources/{started['source']['id']}")).json()
    assert source["status"] == "ready"
    assert len(groq.calls) == 1 and len(local.calls) == 1


async def test_when_every_transcriber_is_unavailable_the_source_fails_saying_why(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    groq = FakeTranscriber(
        provider="groq",
        error=TranscriptionUnavailable("Groq's rate limit was reached.", retry_after_seconds=7200),
    )
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()

    await run_worker([groq])

    source = (await client.get(f"/sources/{started['source']['id']}")).json()
    assert source["status"] == "failed"
    assert source["error"] == (
        "Every transcription provider is unavailable right now. "
        "groq: Groq's rate limit was reached. It resets in 2 hours."
    )


async def test_speaker_names_come_from_the_next_provider_when_the_first_is_unavailable(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    extractors = [
        FakeSpeakerExtractor(
            provider="groq", error=SpeakerExtractionUnavailable("Groq's quota ran out.")
        ),
        FakeSpeakerExtractor(Speakers(hosts=["Ada"], guests=["Grace"]), provider="gemini"),
    ]
    started = (
        await client.post("/sources/youtube", json={"url": "https://youtu.be/dQw4w9WgXcQ"})
    ).json()

    await run_worker(FakeTranscriber(), speaker_extractor=extractors)

    source = (await client.get(f"/sources/{started['source']['id']}")).json()
    assert (source["hosts"], source["guests"]) == (["Ada"], ["Grace"])
