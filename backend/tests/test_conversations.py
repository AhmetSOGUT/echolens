"""Stored conversations: questions asked in a conversation are kept, so it can be listed,
reopened, continued and deleted."""

import json

import httpx

from echolens.config import Settings
from echolens.generation import GenerationError
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeGenerator, FakeQueryRewriter, FakeTranscriber

UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"
QUESTION = "Where does Qdrant keep embeddings?"
FOLLOW_UP = "Who said that?"


async def _ingest(client: httpx.AsyncClient, run_worker: WorkerRunner) -> str:
    response = await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))
    source_id: str = response.json()["source"]["id"]
    return source_id


async def _conversation(client: httpx.AsyncClient, **body: object) -> dict[str, object]:
    response = await client.post("/conversations", json=body)
    assert response.status_code == 201
    conversation: dict[str, object] = response.json()
    return conversation


async def test_a_new_conversation_is_empty_and_untitled(client: httpx.AsyncClient) -> None:
    conversation = await _conversation(client)

    assert conversation["title"] == ""
    assert conversation["turn_count"] == 0
    assert conversation["source_ids"] is None
    stored = (await client.get(f"/conversations/{conversation['id']}")).json()
    assert stored["turns"] == []


async def test_a_question_asked_in_a_conversation_is_stored_with_its_answer(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest(client, run_worker)
    conversation = await _conversation(client)

    answer = (
        await client.post(
            "/ask", json={"question": QUESTION, "conversation_id": conversation["id"]}
        )
    ).json()

    stored = (await client.get(f"/conversations/{conversation['id']}")).json()
    assert stored["title"] == QUESTION
    assert stored["turn_count"] == 1
    [turn] = stored["turns"]
    assert turn["question"] == QUESTION
    assert turn["answer"] == answer
    assert turn["answer"]["citations"][0]["source_title"] == "talk.mp3"


async def test_a_streamed_answer_is_stored_too(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest(client, run_worker)
    conversation = await _conversation(client)

    streamed = await client.post(
        "/ask",
        json={"question": QUESTION, "conversation_id": conversation["id"]},
        headers={"Accept": "text/event-stream"},
    )

    [answer] = [
        json.loads(event.split("data: ", 1)[1])
        for event in streamed.text.split("\n\n")
        if event.startswith("event: answer")
    ]
    [turn] = (await client.get(f"/conversations/{conversation['id']}")).json()["turns"]
    assert turn["answer"] == answer


async def test_a_follow_up_is_rewritten_with_the_stored_conversation(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    rewriter = FakeQueryRewriter()
    async with make_client(settings, rewriter=rewriter) as client:
        await _ingest(client, run_worker)
        conversation = await _conversation(client)
        ask = {"conversation_id": conversation["id"]}
        first = (await client.post("/ask", json={"question": QUESTION, **ask})).json()

        follow_up = (await client.post("/ask", json={"question": FOLLOW_UP, **ask})).json()

        stored = (await client.get(f"/conversations/{conversation['id']}")).json()

    assert follow_up["rewritten_query"] == f"{FOLLOW_UP} ({QUESTION})"
    [(question, history)] = rewriter.calls
    assert question == FOLLOW_UP
    assert [(t.question, t.answer) for t in history] == [(QUESTION, first["answer"])]
    assert [t["question"] for t in stored["turns"]] == [QUESTION, FOLLOW_UP]
    assert stored["title"] == QUESTION  # the first question keeps titling it


async def test_the_scope_of_the_last_question_is_kept(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = await _ingest(client, run_worker)
    conversation = await _conversation(client)

    await client.post(
        "/ask",
        json={
            "question": QUESTION,
            "conversation_id": conversation["id"],
            "source_ids": [source_id],
        },
    )

    stored = (await client.get(f"/conversations/{conversation['id']}")).json()
    assert stored["source_ids"] == [source_id]


async def test_a_conversation_can_start_scoped_to_sources(client: httpx.AsyncClient) -> None:
    conversation = await _conversation(client, source_ids=[UNKNOWN_ID])

    assert conversation["source_ids"] == [UNKNOWN_ID]


async def test_conversations_are_listed_the_one_last_asked_in_first(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest(client, run_worker)
    older = await _conversation(client)
    newer = await _conversation(client)
    await client.post("/ask", json={"question": "Newer?", "conversation_id": newer["id"]})
    await client.post("/ask", json={"question": "Older?", "conversation_id": older["id"]})

    listed = (await client.get("/conversations")).json()

    assert [(c["id"], c["title"], c["turn_count"]) for c in listed] == [
        (older["id"], "Older?", 1),
        (newer["id"], "Newer?", 1),
    ]


async def test_a_long_first_question_is_cut_for_the_title(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest(client, run_worker)
    conversation = await _conversation(client)
    question = "Where does Qdrant keep embeddings " + "and why " * 40 + "?"

    await client.post("/ask", json={"question": question, "conversation_id": conversation["id"]})

    stored = (await client.get(f"/conversations/{conversation['id']}")).json()
    assert stored["title"] == question[:120]
    assert stored["turns"][0]["question"] == question


async def test_a_failed_answer_is_not_stored(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator(error=GenerationError("Groq's rate limit was reached."))
    async with make_client(settings, generator=generator) as client:
        await _ingest(client, run_worker)
        conversation = await _conversation(client)

        response = await client.post(
            "/ask", json={"question": QUESTION, "conversation_id": conversation["id"]}
        )
        stored = (await client.get(f"/conversations/{conversation['id']}")).json()

    assert response.status_code == 503
    assert stored["turns"] == []
    assert stored["title"] == ""


async def test_a_deleted_conversation_is_gone(client: httpx.AsyncClient) -> None:
    conversation = await _conversation(client)

    response = await client.delete(f"/conversations/{conversation['id']}")

    assert response.status_code == 204
    assert (await client.get(f"/conversations/{conversation['id']}")).status_code == 404
    assert (await client.get("/conversations")).json() == []


async def test_an_unknown_conversation_is_not_found(client: httpx.AsyncClient) -> None:
    assert (await client.get(f"/conversations/{UNKNOWN_ID}")).status_code == 404
    assert (await client.delete(f"/conversations/{UNKNOWN_ID}")).status_code == 404
    response = await client.post("/ask", json={"question": QUESTION, "conversation_id": UNKNOWN_ID})
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found."


async def test_a_stored_conversation_takes_no_history(client: httpx.AsyncClient) -> None:
    conversation = await _conversation(client)

    response = await client.post(
        "/ask",
        json={
            "question": FOLLOW_UP,
            "conversation_id": conversation["id"],
            "history": [{"question": QUESTION, "answer": "In Qdrant."}],
        },
    )

    assert response.status_code == 422


async def test_a_question_without_a_conversation_is_not_stored(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest(client, run_worker)

    await client.post("/ask", json={"question": QUESTION})

    assert (await client.get("/conversations")).json() == []


async def test_read_only_mode_stores_no_conversation(
    settings: Settings, make_client: ClientFactory
) -> None:
    async with make_client(settings.model_copy(update={"read_only": True})) as client:
        created = await client.post("/conversations", json={})
        asked = await client.post(
            "/ask", json={"question": QUESTION, "conversation_id": UNKNOWN_ID}
        )
        listed = await client.get("/conversations")

    assert created.status_code == 403
    assert asked.status_code == 403
    assert "read-only" in asked.json()["detail"]
    assert listed.status_code == 200
