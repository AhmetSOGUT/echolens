"""The answer generation capability: a question and retrieved passages in, a grounded answer
streamed as it is written."""

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

NO_ANSWER = "NO_ANSWER"
"""What a generator replies, alone, when the passages don't answer the question."""

REPLY_FORMAT = f"""\
Reply with the answer only, as plain text with [n] markers. If the passages don't contain \
the answer, reply with exactly {NO_ANSWER} and nothing else."""
"""The reply format every generator's prompt asks for; `AnswerReader` reads it."""


@dataclass(frozen=True)
class CitableChunk:
    """A retrieved chunk as the generator sees it. `number` is its Citation marker: [number].

    Transcripts don't say who is speaking; `hosts` and `guests` are who the Source's metadata
    says appears in it (empty when unknown), so "who said that?" can be answered."""

    number: int
    source_title: str
    start_seconds: float
    end_seconds: float
    text: str
    hosts: tuple[str, ...] = ()
    guests: tuple[str, ...] = ()


@dataclass(frozen=True)
class GeneratedAnswer:
    """`found` is False when the passages don't answer the question; then `cited` is empty.
    `cited` lists the passage numbers in the order the answer first cites them."""

    found: bool
    text: str
    cited: list[int]


class GenerationError(Exception):
    """Generation failed for a reason worth showing to the user."""


class AnswerGenerator(Protocol):
    """Answers only from the given passages, citing them with [number] markers, in the
    `REPLY_FORMAT`. Yields the reply's text as it is generated."""

    def stream(self, question: str, passages: list[CitableChunk]) -> AsyncIterator[str]: ...


_MARKER = re.compile(r"\[(\d+)\]")
_PARTIAL_MARKER = re.compile(r"\[\d*$")


class AnswerReader:
    """Reads a generator's reply as it streams in: `feed` each piece of it and show what it
    returns; `finish` gives the answer.

    What `feed` returns is safe to show at once: it never starts the reply when that might
    still be NO_ANSWER (in any case, with closing punctuation), and it drops [n] markers that
    point at no passage, holding back a marker until it is complete. An answer that cites no
    passage counts as not found: an uncited claim isn't grounded. Whether it cites one is
    known only at the end, so such an answer may be shown before `finish` withdraws it."""

    def __init__(self, passages: list[CitableChunk]) -> None:
        self._valid = {p.number for p in passages}
        self._pending = ""  # received but not yet shown
        self._shown: list[str] = []

    def feed(self, piece: str) -> str:
        self._pending += piece
        if not self._shown:
            self._pending = self._pending.lstrip()
            if NO_ANSWER.startswith(_as_no_answer(self._pending)):
                return ""  # may still be NO_ANSWER: show nothing yet
        partial = _PARTIAL_MARKER.search(self._pending)
        cut = partial.start() if partial else len(self._pending)
        ready, self._pending = self._pending[:cut], self._pending[cut:]
        return self._show(ready)

    def finish(self) -> GeneratedAnswer:
        if not self._shown and _as_no_answer(self._pending) == NO_ANSWER:
            return GeneratedAnswer(found=False, text="", cited=[])
        self._show(self._pending)
        self._pending = ""
        text = "".join(self._shown).strip()
        cited = list(dict.fromkeys(int(n) for n in _MARKER.findall(text)))
        if not text or not cited:
            return GeneratedAnswer(found=False, text="", cited=[])
        return GeneratedAnswer(found=True, text=text, cited=cited)

    def _show(self, text: str) -> str:
        text = _MARKER.sub(lambda m: m.group(0) if int(m.group(1)) in self._valid else "", text)
        if text:
            self._shown.append(text)
        return text


def _as_no_answer(reply: str) -> str:
    """The reply as NO_ANSWER would read: models vary its case and may end it with a full stop."""
    return reply.strip().rstrip(".!").upper()
