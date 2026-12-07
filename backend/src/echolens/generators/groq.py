"""Answer generation with Groq-hosted open models (free tier: gpt-oss-120b, ~1K requests/day)."""

import json
import re
from typing import Any

import httpx

from echolens.generation import CitableChunk, GeneratedAnswer, GenerationError
from echolens.transcription import format_timestamp

API_URL = "https://api.groq.com/openai/v1/chat/completions"

SYSTEM_PROMPT = """\
You answer questions about a video and podcast archive using ONLY the numbered passages \
the user provides. Each passage is an excerpt of a recording's transcript.

Rules:
- Use only facts stated in the passages. Never use outside knowledge, never guess.
- After every claim, cite the passage(s) it comes from with markers like [1] or [2][3].
- Answer in the language of the question.
- If the passages don't contain the answer, set "found" to false and leave "answer" empty.

Reply with a JSON object only:
{"found": true|false, "answer": "<answer with [n] markers>", "citations": [<cited numbers>]}"""

_MARKER = re.compile(r"\[(\d+)\]")


def _user_prompt(question: str, passages: list[CitableChunk]) -> str:
    blocks = [
        f"[{p.number}] {p.source_title} "
        f"({format_timestamp(p.start_seconds)}-{format_timestamp(p.end_seconds)})\n{p.text}"
        for p in passages
    ]
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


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


class GroqAnswerGenerator:
    def __init__(self, *, api_key: str | None, model: str, timeout_seconds: float = 60) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds

    async def answer(self, question: str, passages: list[CitableChunk]) -> GeneratedAnswer:
        if not self._api_key:
            raise GenerationError("Answering needs a Groq API key: set ECHOLENS_GROQ_API_KEY.")
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    API_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={
                        "model": self._model,
                        "temperature": 0.2,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": _user_prompt(question, passages)},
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
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, LookupError, TypeError) as exc:
            raise GenerationError("Groq returned an unexpected response.") from exc
        return parse_answer(str(content), passages)
