"""Scoping a question to Sources picked one by one, rather than to a Collection."""

import httpx

from echolens.config import Settings
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeGenerator, FakeTranscriber

QUESTION = "Where does Qdrant keep embeddings?"
UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"


async def _same_talk_twice(client: httpx.AsyncClient, run_worker: WorkerRunner) -> dict[str, str]:
    """The same talk, ingested as two Sources, so either could answer. Returns title: id."""
    ids = {}
    for title in ("first.mp3", "second.mp3"):
        response = await client.post("/sources", files={"file": (title, b"ID3", "audio/mpeg")})
        ids[title] = response.json()["source"]["id"]
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))
    return ids


async def test_a_question_scoped_to_sources_cites_only_them(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        ids = await _same_talk_twice(client, run_worker)

        body = (
            await client.post(
                "/ask", json={"question": QUESTION, "source_ids": [ids["second.mp3"]]}
            )
        ).json()

    assert body["found"] is True
    assert {c["source_id"] for c in body["citations"]} == {ids["second.mp3"]}
    # The other Source's chunks never reached the LLM either.
    [(_, passages)] = generator.calls
    assert {p.source_title for p in passages} == {"second.mp3"}


async def test_a_question_scoped_to_several_sources_searches_them_all(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        ids = await _same_talk_twice(client, run_worker)

        await client.post("/ask", json={"question": QUESTION, "source_ids": list(ids.values())})

    [(_, passages)] = generator.calls
    assert {p.source_title for p in passages} == {"first.mp3", "second.mp3"}


async def test_a_question_scoped_to_no_sources_is_not_found(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        await _same_talk_twice(client, run_worker)

        body = (await client.post("/ask", json={"question": QUESTION, "source_ids": []})).json()

    assert body["found"] is False
    assert generator.calls == []


async def test_a_question_scoped_to_an_unknown_source_is_not_found(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _same_talk_twice(client, run_worker)

    body = (
        await client.post("/ask", json={"question": QUESTION, "source_ids": [UNKNOWN_ID]})
    ).json()

    assert body["found"] is False


async def test_a_question_cannot_be_scoped_to_a_collection_and_sources_at_once(
    client: httpx.AsyncClient,
) -> None:
    collection = (await client.post("/collections", json={"name": "Talks"})).json()

    response = await client.post(
        "/ask",
        json={"question": QUESTION, "collection_id": collection["id"], "source_ids": [UNKNOWN_ID]},
    )

    assert response.status_code == 422
    assert "not both" in response.text
