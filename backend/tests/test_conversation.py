"""Conversation mode: a follow-up question is rewritten, with the recent conversation turns,
into a standalone query before retrieval."""

import json

import httpx

from echolens.config import Settings
from echolens.generation import GenerationError
from echolens.transcription import Transcript, TranscriptSegment
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeQueryRewriter, FakeTranscriber

GARDENING_TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(0.0, 15.0, "Tomatoes need plenty of sun."),
        TranscriptSegment(15.0, 30.0, "Water them early in the morning."),
    ],
)

FIRST_TURN = {
    "question": "Do tomatoes need sun?",
    "answer": "Tomatoes need plenty of sun. [1]",
}
# Names nothing; its only word in common with the archive, "that", is in the search talk.
FOLLOW_UP = "Who said that?"


async def _ingest(
    client: httpx.AsyncClient, run_worker: WorkerRunner, name: str, transcript: Transcript
) -> None:
    await client.post("/sources", files={"file": (name, b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=transcript))


async def _ingest_both_talks(client: httpx.AsyncClient, run_worker: WorkerRunner) -> None:
    await _ingest(client, run_worker, "gardening.mp3", GARDENING_TALK)
    await _ingest(client, run_worker, "search-talk.mp3", SEARCH_TALK)


async def test_a_follow_up_is_rewritten_with_the_conversation_and_retrieves_the_right_source(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    rewriter = FakeQueryRewriter()
    async with make_client(settings, rewriter=rewriter) as client:
        await _ingest_both_talks(client, run_worker)

        body = (
            await client.post("/ask", json={"question": FOLLOW_UP, "history": [FIRST_TURN]})
        ).json()

    assert body["rewritten_query"] == "Who said that? (Do tomatoes need sun?)"
    [(question, history)] = rewriter.calls
    assert question == FOLLOW_UP
    assert [(t.question, t.answer) for t in history] == [
        (FIRST_TURN["question"], FIRST_TURN["answer"])
    ]
    [citation] = body["citations"]
    assert citation["source_title"] == "gardening.mp3"


async def test_the_first_question_in_a_conversation_is_searched_for_as_asked(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    rewriter = FakeQueryRewriter()
    async with make_client(settings, rewriter=rewriter) as client:
        await _ingest_both_talks(client, run_worker)

        body = (await client.post("/ask", json={"question": FOLLOW_UP, "history": []})).json()

    assert rewriter.calls == []
    assert body["rewritten_query"] is None
    # Without the conversation, "that" points at nothing: the wrong talk is found.
    [citation] = body["citations"]
    assert citation["source_title"] == "search-talk.mp3"


async def test_a_follow_up_is_rewritten_with_only_the_last_few_turns(
    settings: Settings, make_client: ClientFactory
) -> None:
    rewriter = FakeQueryRewriter()
    history = [{"question": f"Question {n}?", "answer": f"Answer {n}."} for n in range(1, 5)]
    async with make_client(
        settings.model_copy(update={"ask_history_turns": 2}), rewriter=rewriter
    ) as client:
        await client.post("/ask", json={"question": FOLLOW_UP, "history": history})

    [(_, used)] = rewriter.calls
    assert [t.question for t in used] == ["Question 3?", "Question 4?"]


async def test_a_failed_rewrite_is_reported_like_a_failed_answer(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    rewriter = FakeQueryRewriter(error=GenerationError("Groq's rate limit was reached."))
    async with make_client(settings, rewriter=rewriter) as client:
        await _ingest_both_talks(client, run_worker)
        ask = {"question": FOLLOW_UP, "history": [FIRST_TURN]}

        response = await client.post("/ask", json=ask)
        streamed = await client.post("/ask", json=ask, headers={"Accept": "text/event-stream"})

    assert response.status_code == 503
    assert "rate limit" in response.json()["detail"]
    assert "event: error" in streamed.text
    assert "rate limit" in streamed.text


async def test_the_streamed_answer_carries_the_rewritten_query(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest_both_talks(client, run_worker)

    streamed = await client.post(
        "/ask",
        json={"question": FOLLOW_UP, "history": [FIRST_TURN]},
        headers={"Accept": "text/event-stream"},
    )

    [answer] = [
        json.loads(event.split("data: ", 1)[1])
        for event in streamed.text.split("\n\n")
        if event.startswith("event: answer")
    ]
    assert answer["rewritten_query"] == "Who said that? (Do tomatoes need sun?)"
    assert answer["citations"][0]["source_title"] == "gardening.mp3"


async def test_a_follow_up_in_an_empty_collection_is_not_found_without_rewriting(
    settings: Settings, make_client: ClientFactory
) -> None:
    rewriter = FakeQueryRewriter()
    async with make_client(settings, rewriter=rewriter) as client:
        empty = (await client.post("/collections", json={"name": "Empty"})).json()

        body = (
            await client.post(
                "/ask",
                json={"question": FOLLOW_UP, "history": [FIRST_TURN], "collection_id": empty["id"]},
            )
        ).json()

    assert body["found"] is False
    assert rewriter.calls == []


async def test_a_follow_up_to_a_long_answer_is_still_answered(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest_both_talks(client, run_worker)
    long_turn = {"question": FIRST_TURN["question"], "answer": "Tomatoes need sun. " * 5000}

    response = await client.post("/ask", json={"question": FOLLOW_UP, "history": [long_turn]})

    assert response.status_code == 200
    assert response.json()["citations"][0]["source_title"] == "gardening.mp3"
