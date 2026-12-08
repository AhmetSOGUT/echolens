"""The Groq LLM providers against a fake Groq API (no network)."""

import json
from typing import Any

import httpx
import pytest

from echolens.generation import CitableChunk, GenerationError
from echolens.generators.groq import (
    GroqAnswerGenerator,
    GroqQueryRewriter,
    GroqSpeakerExtractor,
)
from echolens.rewriting import ConversationTurn
from echolens.speakers import SpeakerExtractionError, Speakers

PASSAGES = [
    CitableChunk(
        1,
        "Episode 1",
        0.0,
        30.0,
        "Machines will compose music.",
        hosts=("Cindy Cohn",),
        guests=("Ada Lovelace",),
        language="en",
    ),
    CitableChunk(2, "my-upload.mp3", 0.0, 30.0, "Nobody is named here."),
]


class FakeGroq:
    """Replies to every chat request with the given content, and keeps the requests."""

    def __init__(
        self, content: object, *, status_code: int = 200, finish_reason: str = "stop"
    ) -> None:
        self.content = content
        self.status_code = status_code
        self.finish_reason = finish_reason  # why a streamed reply ended
        self.prompts: list[str] = []  # each request's user message

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.prompts.append(body["messages"][1]["content"])
        if body.get("stream"):
            return self._stream(self.content)
        content = self.content if isinstance(self.content, str) else json.dumps(self.content)
        return httpx.Response(
            self.status_code, json={"choices": [{"message": {"content": content}}]}
        )

    def _stream(self, pieces: object) -> httpx.Response:
        """Groq's streamed reply: one Server-Sent Event per piece of content, as Groq sends
        them (a reasoning model's reasoning arrives in its own field, not as content)."""
        assert isinstance(pieces, list)
        chunks: list[dict[str, Any]] = [
            {"choices": [{"delta": {"role": "assistant", "content": ""}}]}
        ]
        chunks.append({"choices": [{"delta": {"reasoning": "Let me look at passage 1."}}]})
        chunks += [{"choices": [{"delta": {"content": p}}]} for p in pieces]
        chunks.append({"choices": [{"delta": {}, "finish_reason": self.finish_reason}]})
        events = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
        return httpx.Response(
            self.status_code,
            headers={"content-type": "text/event-stream"},
            content="".join(events).encode(),
        )


def _extractor(groq: FakeGroq) -> GroqSpeakerExtractor:
    return GroqSpeakerExtractor(
        api_key="test-key", model="openai/gpt-oss-120b", transport=httpx.MockTransport(groq.handle)
    )


async def test_the_extractor_reads_hosts_and_guests_from_the_title_and_description() -> None:
    groq = FakeGroq({"hosts": ["Cindy Cohn", "Cindy Cohn"], "guests": [" Ada Lovelace ", ""]})

    speakers = await _extractor(groq).extract(
        "How to Fix the Internet: Ada Lovelace", "Cindy Cohn talks with Ada Lovelace."
    )

    assert speakers == Speakers(hosts=["Cindy Cohn"], guests=["Ada Lovelace"])
    [prompt] = groq.prompts
    assert "How to Fix the Internet: Ada Lovelace" in prompt
    assert "Cindy Cohn talks with Ada Lovelace." in prompt


@pytest.mark.parametrize(
    ("content", "status_code"),
    [("not json", 200), (["a list"], 200), ({"hosts": []}, 429), ({"hosts": []}, 500)],
)
async def test_the_extractor_reports_a_reply_it_cannot_use_as_an_extraction_error(
    content: object, status_code: int
) -> None:
    with pytest.raises(SpeakerExtractionError):
        await _extractor(FakeGroq(content, status_code=status_code)).extract("A talk", "")


async def test_the_extractor_without_an_api_key_is_an_extraction_error() -> None:
    with pytest.raises(SpeakerExtractionError, match="ECHOLENS_GROQ_API_KEY"):
        await GroqSpeakerExtractor(api_key=None, model="m").extract("A talk", "")


def _generator(groq: FakeGroq) -> GroqAnswerGenerator:
    return GroqAnswerGenerator(
        api_key="test-key", model="openai/gpt-oss-120b", transport=httpx.MockTransport(groq.handle)
    )


async def test_the_answer_streams_its_content_as_groq_sends_it() -> None:
    groq = FakeGroq(["Machines will ", "compose music [", "1]."])

    pieces = [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]

    assert pieces == ["Machines will ", "compose music [", "1]."]


@pytest.mark.parametrize("status_code", [429, 500])
async def test_an_error_reply_to_the_answer_request_is_a_generation_error(
    status_code: int,
) -> None:
    groq = FakeGroq([], status_code=status_code)

    with pytest.raises(GenerationError):
        [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]


async def test_answering_without_an_api_key_is_a_generation_error() -> None:
    generator = GroqAnswerGenerator(api_key=None, model="m")

    with pytest.raises(GenerationError, match="ECHOLENS_GROQ_API_KEY"):
        [p async for p in generator.stream("What will machines do?", PASSAGES)]


async def test_the_answer_prompt_lists_who_appears_in_each_passages_recording() -> None:
    groq = FakeGroq(["Ada Lovelace, probably [1]"])

    [p async for p in _generator(groq).stream("Who said machines will compose music?", PASSAGES)]

    [prompt] = groq.prompts
    assert "Cindy Cohn" in prompt and "Ada Lovelace" in prompt


async def test_an_answer_cut_off_at_the_length_limit_is_a_generation_error() -> None:
    groq = FakeGroq(["Machines will ", "compose [1] and"], finish_reason="length")

    with pytest.raises(GenerationError, match="cut off"):
        [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]


async def test_the_answer_prompt_gives_each_passages_language_so_it_can_be_translated() -> None:
    groq = FakeGroq(["Makineler müzik besteleyecek [1]"])

    [p async for p in _generator(groq).stream("Makineler ne yapacak?", PASSAGES)]

    [prompt] = groq.prompts
    first, second = prompt.split("\n\n[2]")
    assert "Language: en" in first
    assert "Language:" not in second  # unknown for this upload


def _rewriter(groq: FakeGroq) -> GroqQueryRewriter:
    return GroqQueryRewriter(
        api_key="test-key", model="openai/gpt-oss-120b", transport=httpx.MockTransport(groq.handle)
    )


HISTORY = [
    ConversationTurn("Kubernetes nedir?", "Kubernetes bir konteyner orkestratörüdür [1]."),
    ConversationTurn("Kim anlattı?", "Konuşmacı Kelsey Hightower [2]."),
]


async def test_the_rewriter_returns_the_standalone_query_written_from_the_conversation() -> None:
    groq = FakeGroq({"query": " Kelsey Hightower Kubernetes hakkında başka ne söyledi? "})

    query = await _rewriter(groq).rewrite("Başka ne söyledi?", HISTORY)

    assert query == "Kelsey Hightower Kubernetes hakkında başka ne söyledi?"
    [prompt] = groq.prompts
    assert prompt.index("Kubernetes nedir?") < prompt.index("Kim anlattı?")
    assert "Konuşmacı Kelsey Hightower" in prompt
    assert prompt.rstrip().endswith("Başka ne söyledi?")


@pytest.mark.parametrize(
    ("content", "status_code"),
    [("not json", 200), ({"query": ""}, 200), ({"query": 3}, 200), ({"query": "q"}, 429)],
)
async def test_the_rewriter_reports_a_reply_it_cannot_use_as_a_generation_error(
    content: object, status_code: int
) -> None:
    with pytest.raises(GenerationError):
        await _rewriter(FakeGroq(content, status_code=status_code)).rewrite("Why?", HISTORY)
