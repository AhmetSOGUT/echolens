"""The query rewriting capability: a follow-up question and the recent conversation turns in,
a standalone query out, so that retrieval finds what the follow-up's pronouns and references
point at."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from echolens.providers import ServedBy


@dataclass(frozen=True)
class ConversationTurn:
    """An earlier question in the conversation and the answer it got: enough of it to tell
    what a follow-up refers to, which may be only its beginning."""

    question: str
    answer: str


class QueryRewriter(Protocol):
    """Rewrites a follow-up into a question that can be understood without the conversation,
    in the follow-up's language. `history` is oldest first, and never empty. Raises
    `GenerationError` when it fails: `GenerationUnavailable` when it can't serve right now."""

    @property
    def served_by(self) -> ServedBy: ...

    async def rewrite(self, question: str, history: Sequence[ConversationTurn]) -> str: ...
