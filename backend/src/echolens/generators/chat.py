"""Language models behind OpenAI-compatible chat APIs: answer generation, query rewriting
and speaker name extraction. Groq (gpt-oss-120b, ~1K requests/day free), Gemini (Flash-Lite,
free tier) and OpenRouter (free models) all speak this API, and so does Ollama (local models,
the gpu-8gb+ profile)."""

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

import httpx

from echolens.generation import (
    REPLY_FORMAT,
    AnswerCutOff,
    CitableChunk,
    GenerationError,
    GenerationUnavailable,
)
from echolens.providers import ServedBy, retry_after
from echolens.rewriting import ConversationTurn
from echolens.speakers import SpeakerExtractionError, SpeakerExtractionUnavailable, Speakers
from echolens.transcription import format_timestamp


@dataclass(frozen=True)
class ChatApi:
    """An OpenAI-compatible chat completions API."""

    name: str  # how provider chains name it, e.g. "groq"
    label: str  # how messages name it, e.g. "Groq"
    url: str
    key_variable: str | None  # the setting that holds its API key; None: needs none
    # Runs on this machine (Ollama): not running, or without the model, is "not set up".
    local: bool = False


GROQ = ChatApi(
    "groq", "Groq", "https://api.groq.com/openai/v1/chat/completions", "ECHOLENS_GROQ_API_KEY"
)
GEMINI = ChatApi(
    "gemini",
    "Gemini",
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "ECHOLENS_GEMINI_API_KEY",
)
OPENROUTER = ChatApi(
    "openrouter",
    "OpenRouter",
    "https://openrouter.ai/api/v1/chat/completions",
    "ECHOLENS_OPENROUTER_API_KEY",
)
CHAT_APIS = {api.name: api for api in (GROQ, GEMINI, OPENROUTER)}


def ollama_api(url: str) -> ChatApi:
    """Ollama's OpenAI-compatible API at `url` (ECHOLENS_OLLAMA_URL)."""
    return ChatApi("ollama", "Ollama", f"{url.rstrip('/')}/v1/chat/completions", None, local=True)


# Rate limited; out of credits (OpenRouter); overloaded (Gemini's free tier, at busy times).
_UNAVAILABLE = {
    429: "{label}'s rate limit or quota was reached.",
    402: "{label}'s credits are used up.",
    503: "{label} is overloaded.",
}

SYSTEM_PROMPT = (
    """\
You answer questions about a video and podcast archive using ONLY the numbered passages \
the user provides. Each passage is an excerpt of a recording's transcript. Transcripts \
don't say who is speaking; a passage may list the recording's host(s) and guest(s), as \
its title and description name them.

Rules:
- Use only facts stated in the passages. Never use outside knowledge, never guess.
- After every claim, cite the passage(s) it comes from with markers like [1] or [2][3].
- Answer in the language of the question.
- Asked who said something, answer from the listed host(s) and guest(s), and say that it \
is inferred from who appears in the recording, not certain.

"""
    + REPLY_FORMAT
)


def _user_prompt(question: str, passages: list[CitableChunk]) -> str:
    blocks = [
        f"[{p.number}] {p.source_title} "
        f"({format_timestamp(p.start_seconds)}-{format_timestamp(p.end_seconds)})"
        f"{_language_line(p)}{_speakers_line(p)}\n{p.text}"
        for p in passages
    ]
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


def _language_line(passage: CitableChunk) -> str:
    """ "\nLanguage: en" for a passage whose transcript's language is known, else ""."""
    return f"\nLanguage: {passage.language}" if passage.language else ""


def _speakers_line(passage: CitableChunk) -> str:
    """ "\nHost: …; Guests: …" for a passage whose recording names its speakers, else ""."""
    roles = [
        f"{label}: {', '.join(names)}"
        for label, names in (("Host", passage.hosts), ("Guests", passage.guests))
        if names
    ]
    return "\n" + "; ".join(roles) if roles else ""


class ChatClient:
    """Asks one model behind a chat API for replies to a system and a user message."""

    def __init__(
        self,
        api: ChatApi,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake API
    ) -> None:
        self.api = api
        self._api_key = api_key
        self.model = model
        self._timeout = timeout_seconds
        self._transport = transport

    @property
    def served_by(self) -> ServedBy:
        return ServedBy(self.api.name, self.model)

    async def json(self, system: str, user: str, *, timeout_seconds: float | None = None) -> str:
        """Ask for a JSON object; returns its raw content. `timeout_seconds` overrides the
        client's timeout for this request."""
        headers = self._headers()
        request = self._request(system, user, response_format={"type": "json_object"})
        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds or self._timeout, transport=self._transport
            ) as client:
                response = await client.post(self.api.url, headers=headers, json=request)
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc
        self._raise_for_status(response)
        try:
            return str(response.json()["choices"][0]["message"]["content"])
        except (ValueError, LookupError, TypeError) as exc:
            raise GenerationError(f"{self.api.label} returned an unexpected response.") from exc

    async def stream(self, system: str, user: str) -> AsyncIterator[str]:
        """Ask for plain text; yields its content as it streams in (as Server-Sent Events).
        A reasoning model's reasoning is not content and is left out. An error reported in
        the stream before any content (OpenRouter reports rate limits so) is unavailability."""
        headers = self._headers()
        request = self._request(system, user, stream=True)
        try:
            async with (
                httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client,
                client.stream("POST", self.api.url, headers=headers, json=request) as response,
            ):
                if response.status_code >= 400:
                    await response.aread()
                    self._raise_for_status(response)
                started = False
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        return
                    if content := self._delta_content(data, started=started):
                        started = True
                        yield content
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc

    def _delta_content(self, data: str, *, started: bool) -> str:
        """The content in one streamed chunk of the reply; "" when it carries none.
        `started`: whether the reply's content has started."""
        label = self.api.label
        try:
            chunk = json.loads(data)
            if "error" in chunk:
                if not started:
                    raise GenerationUnavailable(f"{label} reported an error before answering.")
                raise GenerationError(f"{label} stopped with an error while answering.")
            if not chunk.get("choices"):
                return ""  # e.g. a usage report
            [choice] = chunk["choices"]
            if choice.get("finish_reason") == "length":
                raise AnswerCutOff(f"{label}'s answer was cut off at its length limit.")
            content = (choice.get("delta") or {}).get("content")
        except (ValueError, LookupError, TypeError, AttributeError) as exc:
            raise GenerationError(f"{label} returned an unexpected response.") from exc
        return content if isinstance(content, str) else ""

    def _headers(self) -> dict[str, str]:
        if self.api.key_variable is None:
            return {}
        if not self._api_key:
            raise GenerationUnavailable(
                f"{self.api.label} needs an API key: set {self.api.key_variable}."
            )
        return {"Authorization": f"Bearer {self._api_key}"}

    def _request(self, system: str, user: str, **options: object) -> dict[str, object]:
        """A chat request for one system and one user message, with the given extra options."""
        return {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            **options,
        }

    def _unreachable(self, exc: httpx.HTTPError) -> GenerationError:
        if self.api.local and isinstance(exc, httpx.ConnectError):
            base_url = self.api.url.removesuffix("/v1/chat/completions")
            return GenerationUnavailable(f"{self.api.label} isn't running at {base_url}.")
        return GenerationError(f"Could not reach {self.api.label}: {type(exc).__name__}.")

    def _raise_for_status(self, response: httpx.Response) -> None:
        label = self.api.label
        if reason := _UNAVAILABLE.get(response.status_code):
            raise GenerationUnavailable(
                reason.format(label=label),
                retry_after_seconds=retry_after(response),
            )
        if self.api.local and response.status_code == 404:
            raise GenerationUnavailable(
                f"{label} doesn't have {self.model}: run `ollama pull {self.model}`."
            )
        if response.status_code >= 400:
            raise GenerationError(f"{label} returned an error (HTTP {response.status_code}).")


class ChatAnswerGenerator:
    def __init__(self, client: ChatClient) -> None:
        self._client = client

    @property
    def served_by(self) -> ServedBy:
        return self._client.served_by

    async def stream(self, question: str, passages: list[CitableChunk]) -> AsyncIterator[str]:
        async for content in self._client.stream(SYSTEM_PROMPT, _user_prompt(question, passages)):
            yield content


REWRITE_PROMPT = """\
You rewrite the user's follow-up question about a video and podcast archive into a \
standalone question, which a search engine will run without seeing the conversation.

- Replace pronouns and references ("that", "he", "the second point") with what they refer \
to in the conversation: names, topics, claims.
- Keep the follow-up's meaning and its language. Don't answer it, don't add facts.
- If the follow-up already stands on its own, return it unchanged.

Reply with a JSON object only: {"query": "<standalone question>"}"""


def _rewrite_prompt(question: str, history: Sequence[ConversationTurn]) -> str:
    turns = [f"User: {t.question}\nAssistant: {t.answer}" for t in history]
    return "Conversation:\n\n" + "\n\n".join(turns) + f"\n\nFollow-up: {question}"


def _read_query(content: str) -> str | None:
    """The standalone question in the model's JSON reply; None when it gave none."""
    try:
        query = json.loads(content)["query"]
    except (ValueError, LookupError, TypeError):
        return None
    if not isinstance(query, str):
        return None
    return query.strip() or None


class ChatQueryRewriter:
    """Rewrites a follow-up into a standalone query from the conversation's recent turns."""

    def __init__(self, client: ChatClient) -> None:
        self._client = client

    @property
    def served_by(self) -> ServedBy:
        return self._client.served_by

    async def rewrite(self, question: str, history: Sequence[ConversationTurn]) -> str:
        content = await self._client.json(
            REWRITE_PROMPT, _rewrite_prompt(question, history), timeout_seconds=30
        )
        query = _read_query(content)
        if query is None:
            raise GenerationError(
                f"{self._client.api.label} returned an unreadable rewritten question."
            )
        return query


SPEAKERS_PROMPT = """\
You read the title and description of a video or podcast episode and name the people who \
speak in it.

- "hosts": the people who host or present it.
- "guests": the people who are interviewed, invited, or give the talk.
Use only names written in the title or description, exactly as written. Never guess. \
Leave a list empty when the text doesn't say. Don't list people who are only mentioned \
(e.g. a book's author), sponsors, organisations or channels.

Reply with a JSON object only: {"hosts": ["<name>", ...], "guests": ["<name>", ...]}"""


def parse_speakers(content: str) -> Speakers:
    """Read the model's JSON reply: a list of names per role, each name once."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise SpeakerExtractionError("The language model returned unreadable names.") from exc
    if not isinstance(data, dict):
        raise SpeakerExtractionError("The language model returned unreadable names.")

    def names(role: str) -> list[str]:
        value = data.get(role) or []
        if not isinstance(value, list):
            return []
        return list(dict.fromkeys(n.strip() for n in value if isinstance(n, str) and n.strip()))

    hosts = names("hosts")
    return Speakers(hosts=hosts, guests=[n for n in names("guests") if n not in hosts])


class ChatSpeakerExtractor:
    """Names a recording's hosts and guests from its title and description."""

    def __init__(self, client: ChatClient) -> None:
        self._client = client

    @property
    def served_by(self) -> ServedBy:
        return self._client.served_by

    async def extract(self, title: str, description: str) -> Speakers:
        try:
            content = await self._client.json(
                SPEAKERS_PROMPT, f"Title: {title}\n\nDescription:\n{description}"
            )
        except GenerationUnavailable as exc:
            raise SpeakerExtractionUnavailable(
                str(exc), retry_after_seconds=exc.retry_after_seconds
            ) from exc
        except GenerationError as exc:
            raise SpeakerExtractionError(str(exc)) from exc
        return parse_speakers(content)
