"""Ask: retrieve the chunks relevant to a question and answer from them with Citations."""

import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass

from opentelemetry.trace import Span, Tracer

from echolens import telemetry
from echolens.chunk_index import ChunkIndex, ScoredChunk
from echolens.embedding import Embedder
from echolens.generation import (
    AnswerCutOff,
    AnswerGenerator,
    AnswerReader,
    CitableChunk,
    GenerationError,
)
from echolens.ingestion import CitedSource
from echolens.providers import (
    ProvidersExhausted,
    ServedBy,
    first_available,
    stream_first_available,
)
from echolens.rewriting import ConversationTurn, QueryRewriter
from echolens.sources import SourceKind
from echolens.telemetry import record_served_by, stage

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
    # The provider that generated the answer; None when no provider was asked.
    served_by: ServedBy | None = None


@dataclass(frozen=True)
class AnswerDelta:
    """The next piece of the answer's text, as it is generated."""

    text: str


# What Citations show about the Sources with these ids; a Source that no longer exists is
# left out.
SourceLookup = Callable[[set[uuid.UUID]], Awaitable[dict[uuid.UUID, CitedSource]]]


async def retrieve(
    query: str,
    *,
    embedder: Embedder,
    index: ChunkIndex,
    top_k: int,
    min_score: float,
    source_ids: set[uuid.UUID] | None = None,
) -> list[ScoredChunk]:
    """The chunks most similar to the query, best first: at most `top_k`, none scoring
    below `min_score`; from the given Sources only, or from all when `source_ids` is None."""
    hits = await index.search(await embedder.embed_query(query), limit=top_k, source_ids=source_ids)
    return [h for h in hits if h.score >= min_score]


def _not_found(rewritten_query: str | None, served_by: ServedBy | None = None) -> Answer:
    return Answer(
        found=False,
        text=NOT_FOUND,
        citations=[],
        rewritten_query=rewritten_query,
        served_by=served_by,
    )


async def ask_streaming(
    question: str,
    *,
    sources: SourceLookup,
    embedder: Embedder,
    index: ChunkIndex,
    generators: Sequence[AnswerGenerator],
    top_k: int,
    min_score: float,
    source_ids: set[uuid.UUID] | None = None,
    history: Sequence[ConversationTurn] = (),
    rewriters: Sequence[QueryRewriter],
    tracer: Tracer | None = None,
) -> AsyncIterator[AnswerDelta | Answer]:
    """Answer from the archive only: from the given Sources, or from all of them when
    `source_ids` is None. A follow-up, a question asked after the conversation's earlier
    turns in `history` (oldest first), is first rewritten into a standalone query; that
    query is searched for and answered, by the first of the `generators` that is available.
    Yields the answer's text in pieces as it is
    generated, then the Answer with its Citations, always last. When nothing relevant is
    retrieved, or the generator finds the evidence insufficient, the Answer is NOT_FOUND;
    its text replaces any pieces streamed before.

    Each question is traced with `tracer`: an `ask` span, with a child span per stage
    (rewrite, retrieve, generate) naming the provider that served it."""
    tracer = tracer or telemetry.tracer(None)
    with stage(tracer, "ask") as root:
        # Closed with the outer generator (a client that stopped reading), so the stage
        # span it holds open ends before the `ask` span.
        events = _ask(
            question,
            sources=sources,
            embedder=embedder,
            index=index,
            generators=generators,
            top_k=top_k,
            min_score=min_score,
            source_ids=source_ids,
            history=history,
            rewriters=rewriters,
            tracer=tracer,
            root=root,
        )
        async with aclosing(events):
            async for event in events:
                if isinstance(event, Answer):
                    root.set_attribute("echolens.found", event.found)
                yield event


async def _ask(
    question: str,
    *,
    sources: SourceLookup,
    embedder: Embedder,
    index: ChunkIndex,
    generators: Sequence[AnswerGenerator],
    top_k: int,
    min_score: float,
    source_ids: set[uuid.UUID] | None,
    history: Sequence[ConversationTurn],
    rewriters: Sequence[QueryRewriter],
    tracer: Tracer,
    root: Span,
) -> AsyncGenerator[AnswerDelta | Answer]:
    if source_ids is not None and not source_ids:
        yield _not_found(None)  # nothing to search: no need to rewrite a follow-up
        return
    rewritten_query = None
    if history:
        with stage(tracer, "rewrite", root) as span:
            try:
                rewritten_query, served_by = await first_available(
                    "query rewriting", rewriters, lambda r: r.rewrite(question, history)
                )
            except ProvidersExhausted as exc:
                raise GenerationError(str(exc)) from exc
            record_served_by(span, served_by)
        question = rewritten_query
    with stage(tracer, "retrieve", root) as span:
        hits = await retrieve(
            question,
            embedder=embedder,
            index=index,
            top_k=top_k,
            min_score=min_score,
            source_ids=source_ids,
        )
        found = await sources({h.source_id for h in hits})
        # A Source deleted after indexing is missing; its chunks are no longer evidence.
        retrieved: dict[int, tuple[ScoredChunk, CitedSource]] = {
            number: (hit, found[hit.source_id])
            for number, hit in enumerate((h for h in hits if h.source_id in found), start=1)
        }
        span.set_attribute("echolens.retrieved_chunks", len(retrieved))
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
    with stage(tracer, "generate", root) as span:
        try:
            pieces, served_by = await stream_first_available(
                "answer", generators, lambda generator: generator.stream(question, passages)
            )
        except ProvidersExhausted as exc:
            raise GenerationError(str(exc)) from exc
        record_served_by(span, served_by)
        try:
            async for piece in pieces:
                if shown := reader.feed(piece):
                    yield AnswerDelta(shown)
        except AnswerCutOff:
            if not reader.answer_complete:
                raise
            generated = reader.finish(cut_off=True)  # only translations were cut off
        else:
            generated = reader.finish()
        span.set_attribute("echolens.found", generated.found)
    if not generated.found:
        yield _not_found(rewritten_query, served_by)
        return
    yield Answer(
        found=True,
        text=generated.text,
        citations=[
            _citation(number, *retrieved[number], generated.translations.get(number))
            for number in generated.cited
        ],
        rewritten_query=rewritten_query,
        served_by=served_by,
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
