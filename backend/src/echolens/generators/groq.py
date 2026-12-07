"""Groq-hosted open models (free tier: gpt-oss-120b, ~1K requests/day): answer generation
and speaker name extraction."""

import json
import re
from typing import Any

import httpx

from echolens.generation import CitableChunk, GeneratedAnswer, GenerationError
from echolens.speakers import SpeakerExtractionError, Speakers
from echolens.transcription import format_timestamp

API_URL = "https://api.groq.com/openai/v1/chat/completions"

SYSTEM_PROMPT = """\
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
- If the passages don't contain the answer, set "found" to false and leave "answer" empty.

Reply with a JSON object only:
{"found": true|false, "answer": "<answer with [n] markers>", "citations": [<cited numbers>]}"""

_MARKER = re.compile(r"\[(\d+)\]")


def _user_prompt(question: str, passages: list[CitableChunk]) -> str:
    blocks = [
        f"[{p.number}] {p.source_title} "
        f"({format_timestamp(p.start_seconds)}-{format_timestamp(p.end_seconds)})"
        f"{_speakers_line(p)}\n{p.text}"
        for p in passages
    ]
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


def _speakers_line(passage: CitableChunk) -> str:
    """ "\nHost: …; Guests: …" for a passage whose recording names its speakers, else ""."""
    roles = [
        f"{label}: {', '.join(names)}"
        for label, names in (("Host", passage.hosts), ("Guests", passage.guests))
        if names
    ]
    return "\n" + "; ".join(roles) if roles else ""


def parse_answer(content: str, passages: list[CitableChunk]) -> GeneratedAnswer:
    """Read the model's JSON reply. An answer that cites no real passage counts as not found:
    an uncited claim isn't grounded."""
    try:
        data: dict[str, Any] = json.loads(content)
    except json.JSONDecodeError as exc:
        raise GenerationError("The language model returned an unreadable answer.") from exc

    if not isinstance(data, dict):
        raise GenerationError("The language model returned an unreadable answer.")
    valid = {p.number for p in passages}
    # Drop markers that point at no retrieved chunk, so every marker left has a Citation.
    text = _MARKER.sub(
        lambda m: m.group(0) if int(m.group(1)) in valid else "", str(data.get("answer") or "")
    ).strip()
    claimed = [n for n in data.get("citations") or [] if type(n) is int]
    marked = [int(n) for n in _MARKER.findall(text)]
    cited = [n for n in dict.fromkeys(marked + claimed) if n in valid]
    if data.get("found") is not True or not text or not cited:
        return GeneratedAnswer(found=False, text="", cited=[])
    return GeneratedAnswer(found=True, text=text, cited=cited)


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
    if not api_key:
        raise GenerationError("Answering needs a Groq API key: set ECHOLENS_GROQ_API_KEY.")
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            response = await client.post(
                API_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
    except httpx.HTTPError as exc:
        raise GenerationError(f"Could not reach Groq: {type(exc).__name__}.") from exc

    if response.status_code == 429:
        raise GenerationError("Groq's rate limit was reached. Try again later.")
    if response.status_code >= 400:
        raise GenerationError(f"Groq could not answer (HTTP {response.status_code}).")
    try:
        return str(response.json()["choices"][0]["message"]["content"])
    except (ValueError, LookupError, TypeError) as exc:
        raise GenerationError("Groq returned an unexpected response.") from exc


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

    async def answer(self, question: str, passages: list[CitableChunk]) -> GeneratedAnswer:
        content = await _chat_json(
            api_key=self._api_key,
            model=self._model,
            system=SYSTEM_PROMPT,
            user=_user_prompt(question, passages),
            timeout_seconds=self._timeout,
            transport=self._transport,
        )
        return parse_answer(content, passages)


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
