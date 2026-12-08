"""Groq-hosted open models (free tier: gpt-oss-120b, ~1K requests/day): answer generation,
query rewriting and speaker name extraction."""

import json
from collections.abc import AsyncIterator, Sequence

import httpx

from echolens.generation import REPLY_FORMAT, AnswerCutOff, CitableChunk, GenerationError
from echolens.rewriting import ConversationTurn
from echolens.speakers import SpeakerExtractionError, Speakers
from echolens.transcription import format_timestamp

API_URL = "https://api.groq.com/openai/v1/chat/completions"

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


async def _chat_json(
    *,
    api_key: str | None,
    model: str,
    system: str,
    user: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> str:
    """Ask a Groq-hosted model for a JSON object; returns its raw content."""
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            response = await client.post(
                API_URL,
                headers=_headers(api_key),
                json=_request(model, system, user, response_format={"type": "json_object"}),
            )
    except httpx.HTTPError as exc:
        raise _unreachable(exc) from exc
    _raise_for_status(response)
    try:
        return str(response.json()["choices"][0]["message"]["content"])
    except (ValueError, LookupError, TypeError) as exc:
        raise GenerationError("Groq returned an unexpected response.") from exc


async def _chat_stream(
    *,
    api_key: str | None,
    model: str,
    system: str,
    user: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> AsyncIterator[str]:
    """Ask a Groq-hosted model for plain text; yields its content as Groq streams it (as
    Server-Sent Events). A reasoning model's reasoning is not content and is left out."""
    headers = _headers(api_key)
    request = _request(model, system, user, stream=True)
    try:
        async with (
            httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client,
            client.stream("POST", API_URL, headers=headers, json=request) as response,
        ):
            if response.status_code >= 400:
                await response.aread()
                _raise_for_status(response)
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line.removeprefix("data:").strip()
                if data == "[DONE]":
                    return
                if content := _delta_content(data):
                    yield content
    except httpx.HTTPError as exc:
        raise _unreachable(exc) from exc


def _delta_content(data: str) -> str:
    """The content in one streamed chunk of Groq's reply; "" when it carries none."""
    try:
        chunk = json.loads(data)
        if "error" in chunk:
            raise GenerationError("Groq stopped with an error while answering.")
        [choice] = chunk["choices"]
        if choice.get("finish_reason") == "length":
            raise AnswerCutOff("Groq's answer was cut off at its length limit.")
        content = choice["delta"].get("content")
    except (ValueError, LookupError, TypeError, AttributeError) as exc:
        raise GenerationError("Groq returned an unexpected response.") from exc
    return content if isinstance(content, str) else ""


def _headers(api_key: str | None) -> dict[str, str]:
    if not api_key:
        raise GenerationError("Groq needs an API key: set ECHOLENS_GROQ_API_KEY.")
    return {"Authorization": f"Bearer {api_key}"}


def _request(model: str, system: str, user: str, **options: object) -> dict[str, object]:
    """A chat request for one system and one user message, with the given extra options."""
    return {
        "model": model,
        "temperature": 0.2,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        **options,
    }


def _unreachable(exc: httpx.HTTPError) -> GenerationError:
    return GenerationError(f"Could not reach Groq: {type(exc).__name__}.")


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise GenerationError("Groq's rate limit was reached. Try again later.")
    if response.status_code >= 400:
        raise GenerationError(f"Groq returned an error (HTTP {response.status_code}).")


class GroqAnswerGenerator:
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake Groq
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._transport = transport

    async def stream(self, question: str, passages: list[CitableChunk]) -> AsyncIterator[str]:
        async for content in _chat_stream(
            api_key=self._api_key,
            model=self._model,
            system=SYSTEM_PROMPT,
            user=_user_prompt(question, passages),
            timeout_seconds=self._timeout,
            transport=self._transport,
        ):
            yield content


REWRITE_PROMPT = """\
You rewrite the user's follow-up question about a video and podcast archive into a \
standalone question, which a search engine will run without seeing the conversation.

- Replace pronouns and references ("that", "he", "the second point") with what they refer \
to in the conversation: names, topics, claims.
- Keep the follow-up's meaning and its language. Don't answer it, don't add facts.
- If the follow-up already stands on its own, return it unchanged.

Reply with a JSON object only: {"query": "<standalone question>"}"""

# Enough of each earlier answer to resolve references to it, without a huge prompt.
_MAX_ANSWER_CHARS = 2000


def _rewrite_prompt(question: str, history: Sequence[ConversationTurn]) -> str:
    turns = [f"User: {t.question}\nAssistant: {t.answer[:_MAX_ANSWER_CHARS]}" for t in history]
    return "Conversation:\n\n" + "\n\n".join(turns) + f"\n\nFollow-up: {question}"


class GroqQueryRewriter:
    """Rewrites a follow-up into a standalone query from the conversation's recent turns."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 30,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake Groq
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._transport = transport

    async def rewrite(self, question: str, history: Sequence[ConversationTurn]) -> str:
        content = await _chat_json(
            api_key=self._api_key,
            model=self._model,
            system=REWRITE_PROMPT,
            user=_rewrite_prompt(question, history),
            timeout_seconds=self._timeout,
            transport=self._transport,
        )
        try:
            query = json.loads(content)["query"]
        except (ValueError, LookupError, TypeError) as exc:
            raise GenerationError("Groq returned an unreadable rewritten question.") from exc
        if not isinstance(query, str) or not query.strip():
            raise GenerationError("Groq returned an unreadable rewritten question.")
        return query.strip()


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


class GroqSpeakerExtractor:
    """Names a recording's hosts and guests from its title and description."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake Groq
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._transport = transport

    async def extract(self, title: str, description: str) -> Speakers:
        try:
            content = await _chat_json(
                api_key=self._api_key,
                model=self._model,
                system=SPEAKERS_PROMPT,
                user=f"Title: {title}\n\nDescription:\n{description}",
                timeout_seconds=self._timeout,
                transport=self._transport,
            )
        except GenerationError as exc:
            raise SpeakerExtractionError(str(exc)) from exc
        return parse_speakers(content)
