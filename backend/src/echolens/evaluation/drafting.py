"""Drafting golden questions: an LLM writes one question per chosen chunk of the corpus, and
the chunk is its expected passage. A follow-up is drafted the same way, with the turn it
follows and its standalone form. Drafts are saved unreviewed; a human checks each one, fixes
it or deletes it, and marks it reviewed, so the set is both large and trustworthy."""

import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from echolens.chunking import chunk_transcript
from echolens.evaluation.golden import Corpus, ExpectedPassage, GoldenQuestion, GoldenSet
from echolens.generation import GenerationError
from echolens.generators.chat import ChatClient
from echolens.providers import ProvidersExhausted, ServedBy, first_available
from echolens.rewriting import ConversationTurn


@dataclass(frozen=True)
class FollowUpDraft:
    """A follow-up and the turn before it: a first question and its answer, then a follow-up
    that only makes sense after them, and the follow-up as a standalone question."""

    first_question: str
    first_answer: str
    follow_up: str
    standalone: str


class QuestionDrafter(Protocol):
    """Raises GenerationError when it can't: GenerationUnavailable when it can't serve right
    now, so the next drafter in the chain is tried."""

    @property
    def served_by(self) -> ServedBy: ...

    async def draft(self, passage: str, language: str) -> str: ...

    async def draft_follow_up(self, passage: str, language: str) -> FollowUpDraft: ...


async def draft_questions(
    corpus: Corpus,
    *,
    drafters: Sequence[QuestionDrafter],
    per_source: int,
    language: str,
    follow_ups_per_source: int = 0,
    corpus_path: str = "corpus.json",
) -> GoldenSet:
    """Up to `per_source` candidate questions and `follow_ups_per_source` follow-ups per
    Source, in `language` (e.g. "tr"), each about its own chunk, the chunks spread evenly
    over the transcript; all unreviewed. Follow-ups never take the first chunk, which is
    often an introduction. A transcript with fewer chunks than asked for gets its plain
    questions first."""
    questions = []
    for source in corpus.sources:
        chosen = _spread(chunk_transcript(source.segments), per_source + follow_ups_per_source)
        # A short transcript gets its plain questions first.
        follow_ups_here = min(follow_ups_per_source, max(len(chosen) - per_source, 0))
        follow_up_at = set(_spread(range(1, len(chosen)), follow_ups_here))
        plain = follow_ups = 0
        for position, chunk in enumerate(chosen):
            expected = [ExpectedPassage(source.key, chunk.start_seconds, chunk.end_seconds)]
            if position in follow_up_at:
                follow_ups += 1
                draft = await _draft_follow_up(drafters, chunk.text, language)
                questions.append(
                    GoldenQuestion(
                        id=f"{source.key}-follow-up-{follow_ups}",
                        question=draft.follow_up,
                        expected=expected,
                        history=[ConversationTurn(draft.first_question, draft.first_answer)],
                        standalone=draft.standalone,
                        reviewed=False,
                    )
                )
            else:
                plain += 1
                question = await _draft_question(drafters, chunk.text, language)
                questions.append(
                    GoldenQuestion(
                        id=f"{source.key}-{plain}",
                        question=question,
                        expected=expected,
                        reviewed=False,
                    )
                )
    return GoldenSet(corpus=corpus, questions=questions, corpus_path=corpus_path)


async def _draft_question(drafters: Sequence[QuestionDrafter], passage: str, language: str) -> str:
    return await _draft(drafters, lambda d: d.draft(passage, language))


async def _draft_follow_up(
    drafters: Sequence[QuestionDrafter], passage: str, language: str
) -> FollowUpDraft:
    return await _draft(drafters, lambda d: d.draft_follow_up(passage, language))


async def _draft[T](
    drafters: Sequence[QuestionDrafter], ask: Callable[[QuestionDrafter], Awaitable[T]]
) -> T:
    """What the first available drafter writes."""
    try:
        drafted, _ = await first_available("question drafting", drafters, ask)
    except ProvidersExhausted as exc:
        raise GenerationError(str(exc)) from exc
    return drafted


def _spread[T](items: Sequence[T], count: int) -> list[T]:
    """`count` items spread evenly from the first, or all of them when there are fewer."""
    if count <= 0:
        return []
    if count >= len(items):
        return list(items)
    step = len(items) / count
    return [items[int(i * step)] for i in range(count)]


DRAFT_PROMPT = """\
You write test questions for a search engine over transcripts of recordings. You get one \
passage of a transcript and a language.

Write one question, in that language, that a curious listener might ask and that this \
passage answers clearly. Ask about the content, not the wording; don't quote the passage, \
and don't mention "the passage", "the speaker" or "the recording". The passage may be in \
another language than the question.

Reply with a JSON object only: {"question": "<the question>"}"""


FOLLOW_UP_FIELDS = ("first_question", "first_answer", "follow_up", "standalone")
FOLLOW_UP_PROMPT = """\
You write test questions for a conversational search engine over transcripts of \
recordings. You get one passage of a transcript and a language.

Write a short conversation, in that language, that a curious listener might have:
- first_question: a question about the passage's topic;
- first_answer: a one- or two-sentence answer to it, from the passage;
- follow_up: a follow-up question that this passage answers, which only makes sense after \
the first turn (it says "it", "they", "that" or "and ...?" instead of naming the topic);
- standalone: the follow-up rewritten to make sense on its own, naming the topic.

Ask about the content, not the wording; don't quote the passage, and don't mention "the \
passage", "the speaker" or "the recording". The passage may be in another language than \
the questions.

Reply with a JSON object only: {"first_question": "...", "first_answer": "...", \
"follow_up": "...", "standalone": "..."}"""


class ChatQuestionDrafter:
    def __init__(self, client: ChatClient) -> None:
        self._client = client

    @property
    def served_by(self) -> ServedBy:
        return self._client.served_by

    async def draft(self, passage: str, language: str) -> str:
        content = await self._client.json(
            DRAFT_PROMPT, f"Language: {language}\n\nPassage:\n{passage}"
        )
        try:
            question = json.loads(content)["question"]
        except (ValueError, LookupError, TypeError) as exc:
            raise GenerationError("The drafter returned an unreadable question.") from exc
        if not isinstance(question, str) or not question.strip():
            raise GenerationError("The drafter returned no question.")
        return question.strip()

    async def draft_follow_up(self, passage: str, language: str) -> FollowUpDraft:
        content = await self._client.json(
            FOLLOW_UP_PROMPT, f"Language: {language}\n\nPassage:\n{passage}"
        )
        try:
            data = json.loads(content)
            fields = [data[name] for name in FOLLOW_UP_FIELDS]
        except (ValueError, LookupError, TypeError) as exc:
            raise GenerationError("The drafter returned an unreadable follow-up.") from exc
        if not all(isinstance(f, str) and f.strip() for f in fields):
            raise GenerationError("The drafter returned an incomplete follow-up.")
        return FollowUpDraft(*(f.strip() for f in fields))
