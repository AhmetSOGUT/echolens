"""Drafting golden questions: an LLM writes one question per chosen chunk of the corpus, and
the chunk is its expected passage. Drafts are saved unreviewed; a human checks each one,
fixes it or deletes it, and marks it reviewed, so the set is both large and trustworthy."""

import json
from collections.abc import Sequence
from typing import Protocol

from echolens.chunking import chunk_transcript
from echolens.evaluation.golden import Corpus, ExpectedPassage, GoldenQuestion, GoldenSet
from echolens.generation import GenerationError
from echolens.generators.chat import ChatClient
from echolens.providers import ProvidersExhausted, ServedBy, first_available


class QuestionDrafter(Protocol):
    """Raises GenerationError when it can't: GenerationUnavailable when it can't serve right
    now, so the next drafter in the chain is tried."""

    @property
    def served_by(self) -> ServedBy: ...

    async def draft(self, passage: str, language: str) -> str: ...


async def draft_questions(
    corpus: Corpus,
    *,
    drafters: Sequence[QuestionDrafter],
    per_source: int,
    language: str,
    corpus_path: str = "corpus.json",
) -> GoldenSet:
    """Up to `per_source` candidate questions per Source, in `language` (e.g. "tr"), from
    chunks spread evenly over its transcript; all unreviewed."""
    questions = []
    for source in corpus.sources:
        chunks = chunk_transcript(source.segments)
        for number, chunk in enumerate(_spread(chunks, per_source), start=1):
            question = await _draft(drafters, chunk.text, language)
            questions.append(
                GoldenQuestion(
                    id=f"{source.key}-{number}",
                    question=question,
                    expected=[ExpectedPassage(source.key, chunk.start_seconds, chunk.end_seconds)],
                    reviewed=False,
                )
            )
    return GoldenSet(corpus=corpus, questions=questions, corpus_path=corpus_path)


async def _draft(drafters: Sequence[QuestionDrafter], passage: str, language: str) -> str:
    """A question the first available drafter writes about the passage."""
    try:
        question, _ = await first_available(
            "question drafting", drafters, lambda d: d.draft(passage, language)
        )
    except ProvidersExhausted as exc:
        raise GenerationError(str(exc)) from exc
    return question


def _spread[T](items: Sequence[T], count: int) -> list[T]:
    """`count` items spread evenly from the first, or all of them when there are fewer."""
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
