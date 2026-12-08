"""Ask: retrieve the chunks relevant to a question and answer from them with Citations."""

import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

import asyncpg

from echolens import ingestion
from echolens.chunk_index import ChunkIndex, ScoredChunk
from echolens.embedding import Embedder
from echolens.generation import AnswerCutOff, AnswerGenerator, AnswerReader, CitableChunk
from echolens.ingestion import CitedSource
from echolens.rewriting import ConversationTurn, QueryRewriter
from echolens.sources import SourceKind

NOT_FOUND = "I couldn't find an answer to that in the archive."


@dataclass(frozen=True)
class Citation:
    """Where a claim comes from. `number` matches the [number] marker in the answer."""

    number: int
    source_id: uuid.UUID
    source_title: str
    source_kind: SourceKind
    channel: str | None  # video Sources only
    video_id: str | None  # video Sources only: where the embedded player seeks
    start_seconds: float
    end_seconds: float
    quote: str  # in the Source's language
    # Into the question's language; None when already in it, or left untranslated.
    translated_quote: str | None
    score: float


@dataclass(frozen=True)
class Answer:
    found: bool
    text: str
    citations: list[Citation]
    # The standalone query a follow-up was rewritten into, and searched for; None for the
    # first question in a conversation, which is searched for as asked.
    rewritten_query: str | None = None


@dataclass(frozen=True)
class AnswerDelta:
    """The next piece of the answer's text, as it is generated."""

    text: str


def _not_found(rewritten_query: str | None) -> Answer:
    return Answer(found=False, text=NOT_FOUND, citations=[], rewritten_query=rewritten_query)


async def ask_streaming(
    question: str,
    *,
    pool: asyncpg.Pool,
    embedder: Embedder,
    index: ChunkIndex,
    generator: AnswerGenerator,
    top_k: int,
    min_score: float,
    source_ids: set[uuid.UUID] | None = None,
    history: Sequence[ConversationTurn] = (),
    rewriter: QueryRewriter | None = None,
) -> AsyncIterator[AnswerDelta | Answer]:
    """Answer from the archive only: from the given Sources, or from all of them when
    `source_ids` is None. A follow-up, a question asked after the conversation's earlier
    turns in `history` (oldest first), is first rewritten into a standalone query; that
    query is searched for and answered. Yields the answer's text in pieces as it is
    generated, then the Answer with its Citations, always last. When nothing relevant is
    retrieved, or the generator finds the evidence insufficient, the Answer is NOT_FOUND;
    its text replaces any pieces streamed before."""
    rewritten_query = None
    if history:
        if rewriter is None:
            raise ValueError("A follow-up needs a QueryRewriter.")
        rewritten_query = await rewriter.rewrite(question, history)
        question = rewritten_query
    if source_ids is not None and not source_ids:
        yield _not_found(rewritten_query)
        return
    hits = await index.search(
        await embedder.embed_query(question), limit=top_k, source_ids=source_ids
    )
    hits = [h for h in hits if h.score >= min_score]
    sources = await ingestion.get_cited_sources(pool, {h.source_id for h in hits})
    # A Source deleted after indexing is missing; its chunks are no longer evidence.
    retrieved: dict[int, tuple[ScoredChunk, CitedSource]] = {
        number: (hit, sources[hit.source_id])
        for number, hit in enumerate((h for h in hits if h.source_id in sources), start=1)
    }
    if not retrieved:
        yield _not_found(rewritten_query)
        return

    passages = [
        CitableChunk(
            number,
            source.title,
            hit.start_seconds,
            hit.end_seconds,
            hit.text,
            hosts=tuple(source.speakers.hosts),
            guests=tuple(source.speakers.guests),
            language=source.language,
        )
        for number, (hit, source) in retrieved.items()
    ]
    reader = AnswerReader(passages)
    try:
        async for piece in generator.stream(question, passages):
            if shown := reader.feed(piece):
                yield AnswerDelta(shown)
    except AnswerCutOff:
        if not reader.answer_complete:
            raise
        generated = reader.finish(cut_off=True)  # only translations were cut off
    else:
        generated = reader.finish()
    if not generated.found:
        yield _not_found(rewritten_query)
        return
    yield Answer(
        found=True,
        text=generated.text,
        citations=[
            _citation(number, *retrieved[number], generated.translations.get(number))
            for number in generated.cited
        ],
        rewritten_query=rewritten_query,
    )


def _citation(
    number: int, chunk: ScoredChunk, source: CitedSource, translated_quote: str | None
) -> Citation:
    return Citation(
        number=number,
        source_id=chunk.source_id,
        source_title=source.title,
        source_kind=source.kind,
        channel=source.channel,
        video_id=source.video_id,
        start_seconds=chunk.start_seconds,
        end_seconds=chunk.end_seconds,
        quote=chunk.text,
        translated_quote=translated_quote,
        score=chunk.score,
    )
