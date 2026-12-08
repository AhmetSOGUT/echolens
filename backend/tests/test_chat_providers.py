"""The language model providers (Groq, Gemini, OpenRouter: OpenAI-compatible chat APIs)
against a fake API (no network)."""

import json
from typing import Any

import httpx
import pytest

from echolens.config import Settings
from echolens.generation import CitableChunk, GenerationError, GenerationUnavailable
from echolens.generators import build_generators, build_rewriters, build_speaker_extractors
from echolens.generators.chat import (
    GEMINI,
    GROQ,
    OPENROUTER,
    ChatAnswerGenerator,
    ChatApi,
    ChatClient,
    ChatQueryRewriter,
    ChatSpeakerExtractor,
    ollama_api,
)
from echolens.providers import ServedBy
from echolens.rewriting import ConversationTurn
from echolens.speakers import SpeakerExtractionError, SpeakerExtractionUnavailable, Speakers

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
        self,
        content: object,
        *,
        status_code: int = 200,
        finish_reason: str = "stop",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.content = content
        self.status_code = status_code
        self.finish_reason = finish_reason  # why a streamed reply ended
        self.headers = headers or {}
        self.prompts: list[str] = []  # each request's user message
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        self.prompts.append(body["messages"][1]["content"])
        if body.get("stream"):
            return self._stream(self.content)
        content = self.content if isinstance(self.content, str) else json.dumps(self.content)
        return httpx.Response(
            self.status_code,
            headers=self.headers,
            json={"choices": [{"message": {"content": content}}]},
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
            headers={"content-type": "text/event-stream", **self.headers},
            content="".join(events).encode(),
        )


def _client(groq: FakeGroq, *, api: ChatApi = GROQ, api_key: str | None = "test-key") -> ChatClient:
    return ChatClient(
        api,
        api_key=api_key,
        model="openai/gpt-oss-120b",
        transport=httpx.MockTransport(groq.handle),
    )


def _extractor(groq: FakeGroq) -> ChatSpeakerExtractor:
    return ChatSpeakerExtractor(_client(groq))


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
    [("not json", 200), (["a list"], 200), ({"hosts": []}, 500)],
)
async def test_the_extractor_reports_a_reply_it_cannot_use_as_an_extraction_error(
    content: object, status_code: int
) -> None:
    with pytest.raises(SpeakerExtractionError):
        await _extractor(FakeGroq(content, status_code=status_code)).extract("A talk", "")


async def test_the_extractor_without_an_api_key_or_over_its_rate_limit_is_unavailable() -> None:
    """So the next extractor in the chain is tried."""
    no_key = ChatSpeakerExtractor(_client(FakeGroq({}), api_key=None))
    rate_limited = _extractor(FakeGroq({}, status_code=429, headers={"retry-after": "30"}))

    with pytest.raises(SpeakerExtractionUnavailable, match="ECHOLENS_GROQ_API_KEY"):
        await no_key.extract("A talk", "")
    with pytest.raises(SpeakerExtractionUnavailable) as limited:
        await rate_limited.extract("A talk", "")
    assert limited.value.retry_after_seconds == 30


def _generator(groq: FakeGroq) -> ChatAnswerGenerator:
    return ChatAnswerGenerator(_client(groq))


async def test_the_answer_streams_its_content_as_groq_sends_it() -> None:
    groq = FakeGroq(["Machines will ", "compose music [", "1]."])

    pieces = [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]

    assert pieces == ["Machines will ", "compose music [", "1]."]


async def test_an_error_reply_to_the_answer_request_is_a_generation_error() -> None:
    groq = FakeGroq([], status_code=500)

    with pytest.raises(GenerationError) as error:
        [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]
    assert not isinstance(error.value, GenerationUnavailable)  # no use trying another


@pytest.mark.parametrize(
    ("status_code", "reason"),
    [(429, "rate limit or quota"), (402, "credits are used up"), (503, "overloaded")],
)
async def test_a_rate_limited_out_of_quota_or_overloaded_provider_is_unavailable(
    status_code: int, reason: str
) -> None:
    groq = FakeGroq([], status_code=status_code, headers={"retry-after": "120"})

    with pytest.raises(GenerationUnavailable, match=reason) as error:
        [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]
    assert error.value.retry_after_seconds == 120


async def test_a_rate_limit_without_a_retry_after_header_has_no_reset_time() -> None:
    groq = FakeGroq([], status_code=429)

    with pytest.raises(GenerationUnavailable) as error:
        [p async for p in _generator(groq).stream("What will machines do?", PASSAGES)]
    assert error.value.retry_after_seconds is None


@pytest.mark.parametrize("api", [GROQ, GEMINI, OPENROUTER])
async def test_a_provider_without_an_api_key_is_unavailable_and_names_the_setting(
    api: ChatApi,
) -> None:
    generator = ChatAnswerGenerator(_client(FakeGroq([]), api=api, api_key=None))

    with pytest.raises(GenerationUnavailable, match=api.key_variable):
        [p async for p in generator.stream("What will machines do?", PASSAGES)]


@pytest.mark.parametrize(
    ("api", "url"),
    [
        (GEMINI, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
        (OPENROUTER, "https://openrouter.ai/api/v1/chat/completions"),
    ],
)
async def test_gemini_and_openrouter_are_asked_through_their_openai_compatible_apis(
    api: ChatApi, url: str
) -> None:
    fake = FakeGroq(["Machines will compose music [1]."])

    pieces = [p async for p in ChatAnswerGenerator(_client(fake, api=api)).stream("Q?", PASSAGES)]

    assert pieces == ["Machines will compose music [1]."]
    [request] = fake.requests
    assert str(request.url) == url
    assert request.headers["authorization"] == "Bearer test-key"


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


def _rewriter(groq: FakeGroq) -> ChatQueryRewriter:
    return ChatQueryRewriter(_client(groq))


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


def test_the_generation_chain_follows_its_setting_with_each_providers_model() -> None:
    settings = Settings(
        generation_chain=["gemini", "openrouter", "groq"],
        gemini_model="gemini-flash-lite-latest",
        openrouter_model="openai/gpt-oss-120b:free",
        groq_model="openai/gpt-oss-120b",
    )

    expected = [
        ServedBy("gemini", "gemini-flash-lite-latest"),
        ServedBy("openrouter", "openai/gpt-oss-120b:free"),
        ServedBy("groq", "openai/gpt-oss-120b"),
    ]
    assert [g.served_by for g in build_generators(settings)] == expected
    assert [r.served_by for r in build_rewriters(settings)] == expected
    assert [e.served_by for e in build_speaker_extractors(settings)] == expected


def test_chains_are_read_from_comma_separated_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHOLENS_GENERATION_CHAIN", "openrouter, groq")
    monkeypatch.setenv("ECHOLENS_TRANSCRIPTION_CHAIN", "groq,faster-whisper")

    settings = Settings()

    assert settings.generation_chain == ["openrouter", "groq"]
    assert settings.transcription_chain == ["groq", "faster-whisper"]


async def test_an_error_in_the_stream_before_any_content_is_unavailable() -> None:
    """OpenRouter's free models report a rate limit this way: HTTP 200, then an error."""
    events = 'data: {"error": {"code": 429, "message": "Rate limit exceeded"}}\n\n'
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=events.encode()
        )
    )
    generator = ChatAnswerGenerator(
        ChatClient(OPENROUTER, api_key="k", model="m", transport=transport)
    )

    with pytest.raises(GenerationUnavailable, match="OpenRouter"):
        [p async for p in generator.stream("Q?", PASSAGES)]


async def test_geminis_retry_delay_in_the_error_body_gives_the_reset_time() -> None:
    body = [
        {
            "error": {
                "code": 429,
                "details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}
                ],
            }
        }
    ]
    transport = httpx.MockTransport(lambda _: httpx.Response(429, json=body))
    generator = ChatAnswerGenerator(ChatClient(GEMINI, api_key="k", model="m", transport=transport))

    with pytest.raises(GenerationUnavailable) as error:
        [p async for p in generator.stream("Q?", PASSAGES)]
    assert error.value.retry_after_seconds == 37


def test_a_replaced_setting_is_reported_rather_than_silently_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHOLENS_TRANSCRIBER", "groq")

    with pytest.warns(UserWarning, match="ECHOLENS_TRANSCRIPTION_CHAIN"):
        Settings()


async def test_ollama_answers_locally_through_its_openai_compatible_api_without_a_key() -> None:
    fake = FakeGroq(["Machines will compose music [1]."])
    settings = Settings(generation_chain=["ollama"], ollama_url="http://gpu-box:11434")
    client = ChatClient(
        ollama_api(settings.ollama_url),
        api_key=None,
        model="qwen2.5:7b",
        transport=httpx.MockTransport(fake.handle),
    )

    pieces = [p async for p in ChatAnswerGenerator(client).stream("Q?", PASSAGES)]

    assert pieces == ["Machines will compose music [1]."]
    [request] = fake.requests
    assert str(request.url) == "http://gpu-box:11434/v1/chat/completions"
    assert "authorization" not in request.headers
    assert [g.served_by for g in build_generators(settings)] == [ServedBy("ollama", "qwen2.5:7b")]


async def test_ollama_not_running_or_without_the_model_is_unavailable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    not_running = ChatClient(
        ollama_api("http://localhost:11434"),
        api_key=None,
        model="qwen2.5:7b",
        transport=httpx.MockTransport(refuse),
    )
    with pytest.raises(GenerationUnavailable, match="Ollama isn't running"):
        [p async for p in ChatAnswerGenerator(not_running).stream("Q?", PASSAGES)]

    no_model = _client(FakeGroq([], status_code=404), api=ollama_api("http://localhost:11434"))
    with pytest.raises(GenerationUnavailable, match="ollama pull"):
        [p async for p in ChatAnswerGenerator(no_model).stream("Q?", PASSAGES)]
