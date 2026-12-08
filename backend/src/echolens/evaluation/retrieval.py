"""Retrieval-only evaluation: no language model is asked, so it is cheap enough for CI.

For each reviewed golden question, the corpus is searched exactly as Ask searches the
archive (`asking.retrieve`), and the chunks found are compared with the expected passages:

- Recall@k: the share of a question's expected passages that a chunk among the first k
  retrieved overlaps, averaged over the questions.
- MRR: the mean of 1/rank of the first retrieved chunk that overlaps an expected passage
  (0 when none does).
"""

from collections.abc import Sequence
from dataclasses import dataclass

from echolens.asking import retrieve
from echolens.chunk_index import ChunkIndex, ScoredChunk
from echolens.chunking import chunk_transcript
from echolens.embedding import Embedder
from echolens.evaluation.golden import Corpus, ExpectedPassage, GoldenQuestion, GoldenSet

# Recall is measured at these k (those below `top_k`) and at `top_k`.
RECALL_KS = (1, 3, 5)


@dataclass(frozen=True)
class RetrievedPassage:
    source: str  # the CorpusSource's key
    start_seconds: float
    end_seconds: float
    score: float


@dataclass(frozen=True)
class QuestionResult:
    id: str
    retrieved: list[RetrievedPassage]  # best first
    recall_at: dict[int, float]
    reciprocal_rank: float


@dataclass(frozen=True)
class RetrievalReport:
    """How well one retrieval configuration (`label`, `top_k`, `min_score`) found the
    expected passages."""

    label: str
    top_k: int
    min_score: float
    questions: int  # the reviewed questions evaluated
    skipped: int  # unreviewed questions, left out
    recall_at: dict[int, float]
    mrr: float
    results: list[QuestionResult]


async def index_corpus(corpus: Corpus, *, embedder: Embedder, index: ChunkIndex) -> None:
    """Chunk and index each corpus Source as ingestion would (idempotent)."""
    for source in corpus.sources:
        chunks = chunk_transcript(source.segments)
        vectors = await embedder.embed_documents([c.text for c in chunks]) if chunks else []
        await index.replace_source(source.id, chunks, vectors)


async def evaluate_retrieval(
    golden: GoldenSet,
    *,
    embedder: Embedder,
    index: ChunkIndex,
    top_k: int,
    min_score: float,
    label: str,
) -> RetrievalReport:
    """Index the golden set's corpus, then score retrieval for each reviewed question."""
    await index_corpus(golden.corpus, embedder=embedder, index=index)
    keys = golden.corpus.keys_by_id()
    cut_offs = recall_ks(top_k)
    reviewed = [q for q in golden.questions if q.reviewed]
    results = []
    for question in reviewed:
        hits = await retrieve(
            question.query,
            embedder=embedder,
            index=index,
            top_k=top_k,
            min_score=min_score,
            source_ids=set(keys),  # only this corpus, whatever else the index holds
        )
        results.append(
            _score_question(
                question, [_passage(hit, keys[hit.source_id]) for hit in hits], cut_offs
            )
        )
    count = len(results)
    return RetrievalReport(
        label=label,
        top_k=top_k,
        min_score=min_score,
        questions=count,
        skipped=len(golden.questions) - count,
        recall_at={k: mean([r.recall_at[k] for r in results]) for k in cut_offs},
        mrr=mean([r.reciprocal_rank for r in results]),
        results=results,
    )


def recall_ks(top_k: int) -> list[int]:
    """The k Recall is measured at, for a search returning `top_k` chunks."""
    return sorted({k for k in RECALL_KS if k < top_k} | {top_k})


def gate_failures(
    report: RetrievalReport, *, k: int, min_recall: float, min_mrr: float
) -> list[str]:
    """What falls below its threshold, in words; empty when the report passes. Recall is
    checked at `k`, one of `recall_ks(report.top_k)`."""
    failures = []
    if report.questions == 0:
        failures.append("No reviewed question was evaluated.")
    if k not in report.recall_at:
        measured = ", ".join(map(str, report.recall_at))
        return [*failures, f"Recall@{k} wasn't measured; choose k from {measured}."]
    recall = report.recall_at[k]
    if recall < min_recall:
        failures.append(f"Recall@{k} is {recall:.3f}, below {min_recall:.3f}.")
    if report.mrr < min_mrr:
        failures.append(f"MRR is {report.mrr:.3f}, below {min_mrr:.3f}.")
    return failures


def _passage(hit: ScoredChunk, source: str) -> RetrievedPassage:
    return RetrievedPassage(source, hit.start_seconds, hit.end_seconds, hit.score)


def _finds(passage: RetrievedPassage, expected: ExpectedPassage) -> bool:
    return expected.found_by(passage.source, passage.start_seconds, passage.end_seconds)


def _score_question(
    question: GoldenQuestion, retrieved: list[RetrievedPassage], cut_offs: Sequence[int]
) -> QuestionResult:
    def recall(k: int) -> float:
        found = [e for e in question.expected if any(_finds(p, e) for p in retrieved[:k])]
        return len(found) / len(question.expected)

    first = next(
        (
            rank
            for rank, passage in enumerate(retrieved, start=1)
            if any(_finds(passage, e) for e in question.expected)
        ),
        None,
    )
    return QuestionResult(
        id=question.id,
        retrieved=retrieved,
        recall_at={k: recall(k) for k in cut_offs},
        reciprocal_rank=1 / first if first else 0.0,
    )


def mean(values: Sequence[float]) -> float:
    """The mean, or 0 when there are no values."""
    return sum(values) / len(values) if values else 0.0
