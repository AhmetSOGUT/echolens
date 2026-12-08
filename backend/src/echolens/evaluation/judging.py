"""LLM-as-judge: scores an answer's faithfulness (is every claim supported by the passages it
cites?) and relevance (does it answer the question that was asked?)."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from echolens.generation import GenerationError
from echolens.generators.chat import ChatClient
from echolens.providers import ServedBy


@dataclass(frozen=True)
class Judgement:
    """Both scores from 0 (worst) to 1 (best)."""

    faithfulness: float
    relevance: float


class AnswerJudge(Protocol):
    """Raises GenerationError when it can't judge: GenerationUnavailable when it can't serve
    right now, so the next judge in the chain is tried."""

    @property
    def served_by(self) -> ServedBy: ...

    async def judge(self, question: str, answer: str, evidence: Sequence[str]) -> Judgement: ...


JUDGE_PROMPT = """\
You grade an answer given by a question-answering system over transcripts of recordings. \
You get the question, the answer, and the transcript passages the answer cites.

- "faithfulness", 1 to 5: is every claim in the answer supported by the passages? 5: all \
of it; 3: partly, some claims aren't in the passages; 1: it contradicts them or makes \
things up. Translation into another language is fine.
- "relevance", 1 to 5: does the answer address what was asked, in the question's \
language? 5: fully; 3: partly or vaguely; 1: not at all.

Reply with a JSON object only: {"faithfulness": <1-5>, "relevance": <1-5>}"""


def parse_judgement(content: str) -> Judgement:
    """Read the judge's 1-5 scores as 0-1."""
    try:
        data = json.loads(content)
        scores = [float(data["faithfulness"]), float(data["relevance"])]
    except (ValueError, LookupError, TypeError) as exc:
        raise GenerationError("The judge returned unreadable scores.") from exc
    faithfulness, relevance = (min(max((s - 1) / 4, 0.0), 1.0) for s in scores)
    return Judgement(faithfulness=faithfulness, relevance=relevance)


class ChatAnswerJudge:
    def __init__(self, client: ChatClient) -> None:
        self._client = client

    @property
    def served_by(self) -> ServedBy:
        return self._client.served_by

    async def judge(self, question: str, answer: str, evidence: Sequence[str]) -> Judgement:
        passages = "\n\n".join(f"[{n}] {text}" for n, text in enumerate(evidence, start=1))
        user = f"Question: {question}\n\nAnswer:\n{answer}\n\nCited passages:\n{passages}"
        return parse_judgement(await self._client.json(JUDGE_PROMPT, user))
