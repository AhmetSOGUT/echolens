"""Speaker names: without diarization, EchoLens still knows who appears in a recording. The
host and guest names are extracted from a video's title and description at ingestion."""

import httpx

from echolens.config import Settings
from echolens.speakers import SpeakerExtractionError, Speakers
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeGenerator, FakeSpeakerExtractor, FakeTranscriber

VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
SPEAKERS = Speakers(hosts=["Cindy Cohn"], guests=["Ada Lovelace", "Alan Turing"])


async def _add(client: httpx.AsyncClient) -> str:
    response = await client.post("/sources/youtube", json={"url": VIDEO_URL})
    assert response.status_code == 202
    source_id: str = response.json()["source"]["id"]
    return source_id


async def test_host_and_guest_names_are_extracted_at_ingestion_and_shown_on_the_source(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = await _add(client)
    extractor = FakeSpeakerExtractor(SPEAKERS)

    await run_worker(FakeTranscriber(), speaker_extractor=extractor)

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["hosts"] == ["Cindy Cohn"]
    assert source["guests"] == ["Ada Lovelace", "Alan Turing"]
    # What the extractor read: the video's title and description.
    assert extractor.calls == [
        ("Search engines, explained", "A conversation about how search works.")
    ]


async def test_a_failed_extraction_leaves_the_source_ready_without_names(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = await _add(client)
    failing = FakeSpeakerExtractor(error=SpeakerExtractionError("Groq's rate limit was reached."))

    await run_worker(FakeTranscriber(transcript=SEARCH_TALK), speaker_extractor=failing)

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["error"] is None
    assert (source["hosts"], source["guests"]) == ([], [])
    answer = await client.post("/ask", json={"question": "Where does Qdrant keep embeddings?"})
    assert answer.json()["found"] is True


async def test_the_answer_generator_gets_the_names_as_source_context(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        await _add(client)
        await run_worker(
            FakeTranscriber(transcript=SEARCH_TALK),
            speaker_extractor=FakeSpeakerExtractor(SPEAKERS),
        )

        body = (
            await client.post("/ask", json={"question": "Who said Qdrant keeps embeddings?"})
        ).json()

    assert body["found"] is True
    [(_, passages)] = generator.calls
    assert {(p.hosts, p.guests) for p in passages} == {
        (("Cindy Cohn",), ("Ada Lovelace", "Alan Turing"))
    }
