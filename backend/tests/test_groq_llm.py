"""The Groq LLM providers against a fake Groq API (no network)."""

import json

import httpx
import pytest

from echolens.generation import CitableChunk
from echolens.generators.groq import GroqAnswerGenerator, GroqSpeakerExtractor
from echolens.speakers import SpeakerExtractionError, Speakers


class FakeGroq:
    """Replies to every chat request with the given content, and keeps the requests."""

    def __init__(self, content: object, *, status_code: int = 200) -> None:
        self.content = content
        self.status_code = status_code
        self.prompts: list[str] = []  # each request's user message

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.prompts.append(json.loads(request.content)["messages"][1]["content"])
        content = self.content if isinstance(self.content, str) else json.dumps(self.content)
        body = {"choices": [{"message": {"content": content}}]}
        return httpx.Response(self.status_code, json=body)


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


async def test_the_answer_prompt_lists_who_appears_in_each_passages_recording() -> None:
    groq = FakeGroq({"found": True, "answer": "Ada Lovelace, probably [1]", "citations": [1]})
    generator = GroqAnswerGenerator(
        api_key="test-key", model="openai/gpt-oss-120b", transport=httpx.MockTransport(groq.handle)
    )
    passages = [
        CitableChunk(
            1,
            "Episode 1",
            0.0,
            30.0,
            "Machines will compose music.",
            hosts=("Cindy Cohn",),
            guests=("Ada Lovelace",),
        ),
        CitableChunk(2, "my-upload.mp3", 0.0, 30.0, "Nobody is named here."),
    ]

    answer = await generator.answer("Who said machines will compose music?", passages)

    assert answer.found and answer.cited == [1]
    [prompt] = groq.prompts
    assert "Host: Cindy Cohn; Guests: Ada Lovelace\nMachines will compose music." in prompt
    assert "(0:00-0:30)\nNobody is named here." in prompt
