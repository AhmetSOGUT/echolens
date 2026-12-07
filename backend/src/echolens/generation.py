"""The answer generation capability: a question and retrieved passages in, a grounded answer."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CitableChunk:
    """A retrieved chunk as the generator sees it. `number` is its Citation marker: [number]."""

    number: int
    source_title: str
    start_seconds: float
    end_seconds: float
    text: str


@dataclass(frozen=True)
class GeneratedAnswer:
    """`found` is False when the passages don't answer the question; then `cited` is empty."""

    found: bool
    text: str
    cited: list[int]


class GenerationError(Exception):
    """Generation failed for a reason worth showing to the user."""


class AnswerGenerator(Protocol):
    """Answers only from the given passages, citing them with [number] markers."""

    async def answer(self, question: str, passages: list[CitableChunk]) -> GeneratedAnswer: ...
