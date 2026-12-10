"""Asking with `Accept: text/event-stream`: the answer streams as Server-Sent Events."""

import json
from typing import Any

import httpx

from echolens.config import Settings
from echolens.generation import AnswerCutOff, GenerationError
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeGenerator, FakeTranscriber

QUESTION = {"question": "Where does Qdrant keep embeddings?"}
STREAM = {"Accept": "text/event-stream"}


async def _ingest_talk(client: httpx.AsyncClient, run_worker: WorkerRunner) -> None:
    await client.post("/sources", files={"file": ("search-talk.mp3", b"ID3", "audio/mpeg")})
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))


async def _events(client: httpx.AsyncClient, body: dict[str, Any]) -> list[tuple[str, Any]]:
    """POST /ask as a stream; the (event, data) pairs in the order they arrived."""
    async with client.stream("POST", "/ask", json=body, headers=STREAM) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        raw = (await response.aread()).decode()
    events = []
    for block in raw.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


async def test_the_answer_streams_piece_by_piece_then_its_citations_arrive(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    await _ingest_talk(client, run_worker)

    events = await _events(client, QUESTION)

    *deltas, (last, answer) = events
    assert len(deltas) > 1
    assert {name for name, _ in deltas} == {"delta"}
    assert last == "answer"
    assert answer["found"] is True
    assert "".join(d["text"] for _, d in deltas) == answer["answer"]
    [citation] = answer["citations"]
    assert f"[{citation['number']}]" in answer["answer"]
    assert "Qdrant keeps those embeddings in collections." in citation["quote"]
    assert (citation["start_seconds"], citation["end_seconds"]) == (120.0, 165.0)


async def test_an_answer_the_evidence_does_not_support_streams_only_the_not_found_answer(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    async with make_client(settings, generator=FakeGenerator(found=False)) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    assert events == [
        (
            "answer",
            {
                "found": False,
                "answer": "I couldn't find an answer to your question in the recordings.",
                "citations": [],
                "rewritten_query": None,
                # It was asked, and found the evidence insufficient.
                "served_by": {"provider": "fake", "model": "fake-model"},
            },
        )
    ]


async def test_a_failure_while_the_answer_streams_ends_the_stream_with_an_error_event(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    failing = FakeGenerator(error=GenerationError("Could not reach Groq."), error_after=3)
    async with make_client(settings, generator=failing) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    *deltas, last = events
    assert deltas and {name for name, _ in deltas} == {"delta"}
    assert last == ("error", {"detail": "Could not reach Groq."})


async def test_a_failure_before_the_answer_starts_is_an_error_event(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    failing = FakeGenerator(error=GenerationError("Groq's rate limit was reached."))
    async with make_client(settings, generator=failing) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    assert events == [("error", {"detail": "Groq's rate limit was reached."})]


async def test_markers_are_streamed_whole_and_only_when_they_point_at_a_passage(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    reply = ["Qdrant keeps them ", "in collections [", "1", "][", "9", "]."]
    async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    *deltas, (_, answer) = events
    shown = [d["text"] for _, d in deltas]
    assert all(text.count("[") == text.count("]") for text in shown)
    assert "".join(shown) == answer["answer"] == "Qdrant keeps them in collections [1]."
    assert [c["number"] for c in answer["citations"]] == [1]


async def test_a_no_answer_reply_split_into_pieces_is_never_shown(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator(reply=[" NO", "_ANS", "WER\n"])
    async with make_client(settings, generator=generator) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    [(name, answer)] = events
    assert name == "answer" and answer["found"] is False


async def test_a_no_answer_reply_with_punctuation_or_in_lower_case_is_never_shown(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    for reply in (["NO_ANSWER", "."], ["no_answer\n"]):
        async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
            await _ingest_talk(client, run_worker)

            events = await _events(client, QUESTION)

        [(name, answer)] = events
        assert name == "answer" and answer["found"] is False


async def test_an_unexpected_failure_while_answering_ends_the_stream_with_an_error_event(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    failing = FakeGenerator(error=RuntimeError("connection lost"), error_after=2)
    async with make_client(settings, generator=failing) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    assert events[-1] == ("error", {"detail": "Something went wrong while answering."})


async def test_translations_after_the_answer_are_never_streamed_and_arrive_with_the_citations(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    reply = [
        "Arşive göre koleksiyonlarda [1].",
        "\n---TRANS",
        "LATIONS---\n[1] Qdrant bu gömmeleri",
        " koleksiyonlarda tutar.",
    ]
    async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    *deltas, (_, answer) = events
    shown = "".join(d["text"] for _, d in deltas)
    assert "TRANS" not in shown and "---" not in shown and "Qdrant bu" not in shown
    assert answer["answer"] == "Arşive göre koleksiyonlarda [1]."
    [citation] = answer["citations"]
    assert citation["translated_quote"] == "Qdrant bu gömmeleri koleksiyonlarda tutar."


async def test_translations_are_read_whatever_way_the_model_writes_their_heading(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    reply = ["Koleksiyonlarda [1].", "\n\n**--- Translations", " ---**\n[1]: Çeviri."]
    async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    *deltas, (_, answer) = events
    assert "ranslations" not in "".join(d["text"] for _, d in deltas)
    assert answer["answer"] == "Koleksiyonlarda [1]."
    assert answer["citations"][0]["translated_quote"] == "Çeviri."


async def test_an_answer_cut_off_while_translating_keeps_the_answer_without_translations(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    reply = ["Koleksiyonlarda [1].", "\n---TRANSLATIONS---\n", "[1] Qdrant bu"]
    cut_off = FakeGenerator(reply=reply, error=AnswerCutOff("cut off"), error_after=3)
    async with make_client(settings, generator=cut_off) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    name, answer = events[-1]
    assert name == "answer" and answer["answer"] == "Koleksiyonlarda [1]."
    assert answer["citations"][0]["translated_quote"] is None  # it was cut off midway


async def test_an_answer_cut_off_before_it_is_complete_is_an_error(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    cut_off = FakeGenerator(error=AnswerCutOff("The answer was cut off."), error_after=2)
    async with make_client(settings, generator=cut_off) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)

    assert events[-1] == ("error", {"detail": "The answer was cut off."})


async def test_not_found_is_said_in_the_question_s_language_and_never_streamed(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    reply = ["NO_ANS", "WER Sorunuza kayıtlarda", " bir yanıt bulamadım."]
    async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
        await _ingest_talk(client, run_worker)

        events = await _events(client, QUESTION)
        plain = (await client.post("/ask", json=QUESTION)).json()

    [(name, answer)] = events  # no delta: nothing was shown before it was known
    assert name == "answer" and answer["found"] is False
    assert answer["answer"] == "Sorunuza kayıtlarda bir yanıt bulamadım."
    assert answer["citations"] == []
    assert plain["answer"] == "Sorunuza kayıtlarda bir yanıt bulamadım."


async def test_not_found_without_a_sentence_gets_the_default_message(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    for reply in (["NO_ANSWER", "."], ["NO_ANSWER: ", "—"]):
        async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
            await _ingest_talk(client, run_worker)

            body = (await client.post("/ask", json=QUESTION)).json()

        assert body["answer"] == "I couldn't find an answer to your question in the recordings."


async def test_a_translation_that_repeats_the_original_keeps_only_the_translation(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    async with make_client(settings) as client:
        await _ingest_talk(client, run_worker)
        quote = (await client.post("/ask", json=QUESTION)).json()["citations"][0]["quote"]
    replies = {
        "bracketed, labelled": f'{quote[:60]}... (Türkçe çeviri: "Qdrant bunları tutar.")',
        "a paragraph of its own": f"{quote}\n\nQdrant bunları tutar.",
        "only bracketed": "(Çeviri: Qdrant bunları tutar.)",
        "as asked": "Qdrant bunları tutar.",
    }
    for how, translation in replies.items():
        reply = ["Koleksiyonlarda [1].", f"\n---TRANSLATIONS---\n[1] {translation}"]
        async with make_client(settings, generator=FakeGenerator(reply=reply)) as client:
            await _ingest_talk(client, run_worker)

            body = (await client.post("/ask", json=QUESTION)).json()

        assert body["citations"][0]["translated_quote"] == "Qdrant bunları tutar.", how
