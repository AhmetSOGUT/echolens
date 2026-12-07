"""Ask: retrieve the chunks relevant to a question and answer from them with Citations."""

import uuid
from dataclasses import dataclass

import asyncpg

from echolens import ingestion
from echolens.chunk_index import ChunkHit, ChunkIndex
from echolens.embedding import Embedder
from echolens.generation import AnswerGenerator, Passage

NOT_FOUND = "I couldn't find an answer to that in the archive."


@dataclass(frozen=True)
class Citation:
    """Where a claim comes from. `number` matches the [number] marker in the answer."""

    number: int
    source_id: uuid.UUID
    source_title: str
    start_seconds: float
    end_seconds: float
    quote: str
    score: float


@dataclass(frozen=True)
class Answer:
    found: bool
    text: str
    citations: list[Citation]


_NOT_FOUND = Answer(found=False, text=NOT_FOUND, citations=[])


async def ask(
    question: str,
    *,
    pool: asyncpg.Pool,
    embedder: Embedder,
    index: ChunkIndex,
    generator: AnswerGenerator,
    top_k: int,
    min_score: float,
) -> Answer:
    """Answer from the archive only. When nothing relevant is retrieved, or the generator
    finds the evidence insufficient, the answer is NOT_FOUND."""
    hits = await index.search(await embedder.embed_query(question), limit=top_k)
    hits = [h for h in hits if h.score >= min_score]
    titles = await ingestion.get_titles(pool, {h.source_id for h in hits})
    # A Source deleted after indexing has no title; its chunks are no longer evidence.
    retrieved: dict[int, tuple[ChunkHit, str]] = {
        number: (hit, titles[hit.source_id])
        for number, hit in enumerate((h for h in hits if h.source_id in titles), start=1)
    }
    if not retrieved:
        return _NOT_FOUND

    generated = await generator.answer(
        question,
        [
            Passage(number, title, hit.start_seconds, hit.end_seconds, hit.text)
            for number, (hit, title) in retrieved.items()
        ],
    )
    if not generated.found:
        return _NOT_FOUND
    return Answer(
        found=True,
        text=generated.text,
        citations=[
            Citation(
                number=number,
                source_id=hit.source_id,
                source_title=title,
                start_seconds=hit.start_seconds,
                end_seconds=hit.end_seconds,
                quote=hit.text,
                score=hit.score,
            )
            for number in generated.cited
            for hit, title in [retrieved[number]]
        ],
    )
