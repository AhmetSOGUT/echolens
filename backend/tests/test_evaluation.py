"""Evaluation: retrieval quality measured on a golden question set (Recall@k, MRR) and gated
on a threshold; answers judged for faithfulness and relevance, with latency; candidate
questions drafted for human review; reports compared across retrieval configurations."""

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from echolens.chunk_index import ChunkIndex
from echolens.cli import main
from echolens.config import Settings
from echolens.evaluation import (
    Corpus,
    CorpusSource,
    ExpectedPassage,
    GoldenQuestion,
    GoldenSet,
    GoldenSetError,
    RetrievalReport,
    draft_questions,
    evaluate_answers,
    evaluate_retrieval,
    gate_failures,
    load_golden_set,
    save_golden_set,
    save_report,
)
from echolens.generation import GenerationUnavailable
from echolens.rewriting import ConversationTurn
from echolens.transcription import TranscriptSegment
from tests.fakes import (
    FakeDrafter,
    FakeEmbedder,
    FakeGenerator,
    FakeJudge,
    FakeQueryRewriter,
)

SEED = Path(__file__).parents[2] / "eval" / "seed" / "golden.json"


def _source(key: str, sentences: list[str]) -> CorpusSource:
    return CorpusSource(
        key=key,
        title=key.replace("-", " ").title(),
        language="en",
        segments=[
            TranscriptSegment(i * 15.0, (i + 1) * 15.0, text) for i, text in enumerate(sentences)
        ],
    )


# Each talk is one 45-second chunk, so a question's passage is found at a known rank.
CORPUS = Corpus(
    sources=[
        _source(
            "search-talk",
            [
                "Qdrant keeps embeddings in collections.",
                "Each point carries a payload with metadata.",
                "Similar meanings end up close together.",
            ],
        ),
        _source(
            "bread-talk",
            [
                "A sourdough starter needs flour and water every day.",
                "The dough rests overnight in the fridge.",
                "Bake it hot in a covered pot.",
            ],
        ),
    ]
)


def _question(
    id: str, question: str, source: str, start: float, end: float, **fields: object
) -> GoldenQuestion:
    return GoldenQuestion(
        id=id,
        question=question,
        expected=[ExpectedPassage(source, start, end)],
        **fields,  # type: ignore[arg-type]
    )


@pytest.fixture
async def index(settings: Settings) -> AsyncIterator[ChunkIndex]:
    index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
    yield index
    await index.close()


async def test_retrieval_is_scored_by_recall_at_k_and_mean_reciprocal_rank(
    index: ChunkIndex,
) -> None:
    golden = GoldenSet(
        corpus=CORPUS,
        questions=[
            # Found first: recall 1, reciprocal rank 1.
            _question("found", "Where does Qdrant keep embeddings?", "search-talk", 0, 15),
            # Expects the bread talk, but shares no words with it: never found.
            _question("missed", "How is Qdrant's payload stored?", "bread-talk", 15, 30),
        ],
    )

    report = await evaluate_retrieval(
        golden, embedder=FakeEmbedder(), index=index, top_k=2, min_score=0.01, label="fake"
    )

    assert report.label == "fake"
    assert report.questions == 2
    assert report.recall_at == {1: 0.5, 2: 0.5}
    assert report.mrr == 0.5
    by_id = {result.id: result for result in report.results}
    assert by_id["found"].reciprocal_rank == 1.0
    assert by_id["missed"].reciprocal_rank == 0.0


async def test_a_follow_up_is_searched_for_by_its_standalone_form_and_drafts_are_left_out(
    index: ChunkIndex,
) -> None:
    golden = GoldenSet(
        corpus=CORPUS,
        questions=[
            _question(
                "follow-up",
                "And how long does it rest?",  # shares no words with the bread talk
                "bread-talk",
                15,
                30,
                history=[ConversationTurn("How is sourdough made?", "With a starter.")],
                standalone="How long does the sourdough dough rest in the fridge?",
            ),
            _question(
                "draft", "Where does Qdrant keep embeddings?", "bread-talk", 0, 15, reviewed=False
            ),
        ],
    )

    report = await evaluate_retrieval(
        golden, embedder=FakeEmbedder(), index=index, top_k=2, min_score=0.01, label="fake"
    )

    assert report.questions == 1
    assert report.skipped == 1
    assert report.mrr == 1.0


async def test_the_gate_fails_below_either_threshold_and_says_which(index: ChunkIndex) -> None:
    golden = GoldenSet(
        corpus=CORPUS,
        questions=[
            _question("found", "Where does Qdrant keep embeddings?", "search-talk", 0, 15),
            _question("missed", "How is Qdrant's payload stored?", "bread-talk", 15, 30),
        ],
    )
    report = await evaluate_retrieval(
        golden, embedder=FakeEmbedder(), index=index, top_k=2, min_score=0.01, label="fake"
    )

    assert gate_failures(report, k=2, min_recall=0.5, min_mrr=0.5) == []
    assert gate_failures(report, k=1, min_recall=0.8, min_mrr=0.4) == [
        "Recall@1 is 0.500, below 0.800."
    ]
    assert gate_failures(report, k=2, min_recall=0.8, min_mrr=0.9) == [
        "Recall@2 is 0.500, below 0.800.",
        "MRR is 0.500, below 0.900.",
    ]
    assert gate_failures(report, k=3, min_recall=0.0, min_mrr=0.0) == [
        "Recall@3 wasn't measured; choose k from 1, 2."
    ]


def test_the_seed_golden_set_is_valid_and_mostly_turkish() -> None:
    golden = load_golden_set(SEED)

    assert len(golden.questions) >= 10
    assert all(q.reviewed for q in golden.questions)
    assert any(q.history for q in golden.questions), "it covers follow-up questions"
    turkish = [q for q in golden.questions if re.search("[çğıöşü]", q.question.lower())]
    assert len(turkish) > len(golden.questions) / 2


def test_a_golden_set_expecting_a_passage_outside_its_transcript_is_refused(
    tmp_path: Path,
) -> None:
    (tmp_path / "corpus.json").write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "key": "talk",
                        "title": "Talk",
                        "language": "en",
                        "segments": [{"start_seconds": 0, "end_seconds": 10, "text": "Hi."}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "golden.json").write_text(
        json.dumps(
            {
                "corpus": "corpus.json",
                "questions": [
                    {
                        "id": "late",
                        "question": "What comes at the end?",
                        "expected": [{"source": "talk", "start_seconds": 5, "end_seconds": 30}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(GoldenSetError, match="outside the transcript"):
        load_golden_set(tmp_path / "golden.json")


async def test_answers_are_judged_for_faithfulness_and_relevance_and_timed(
    index: ChunkIndex,
) -> None:
    golden = GoldenSet(
        corpus=CORPUS,
        questions=[
            _question("answered", "Where does Qdrant keep embeddings?", "search-talk", 0, 15),
            # Nothing relevant is retrieved: not found, so not relevant either.
            _question("unanswered", "Who scored twice yesterday?", "bread-talk", 15, 30),
        ],
    )
    judge = FakeJudge(faithfulness=1.0, relevance=0.75)

    report = await evaluate_answers(
        golden,
        embedder=FakeEmbedder(),
        index=index,
        generators=[FakeGenerator()],
        rewriters=[FakeQueryRewriter()],
        judges=[judge],
        top_k=2,
        min_score=0.01,
        label="fake",
    )

    assert report.questions == 2
    assert report.answered == 0.5
    assert report.faithfulness == 1.0  # of the answered questions
    assert report.relevance == 0.375  # 0.75 and 0
    assert report.cited_expected == 0.5  # the answer cites the expected passage
    by_id = {result.id: result for result in report.results}
    assert by_id["answered"].latency_seconds > 0
    assert by_id["answered"].first_token_seconds is not None
    assert by_id["unanswered"].faithfulness is None
    [(question, answer, evidence)] = judge.calls
    assert question == "Where does Qdrant keep embeddings?"
    assert "[1]" in answer
    assert evidence == [" ".join(s.text for s in CORPUS.sources[0].segments)]


async def test_answers_no_judge_is_available_for_are_kept_but_not_judged(
    index: ChunkIndex,
) -> None:
    golden = GoldenSet(
        corpus=CORPUS,
        questions=[
            _question("one", "Where does Qdrant keep embeddings?", "search-talk", 0, 15),
            _question("two", "Where does the dough rest overnight?", "bread-talk", 15, 30),
        ],
    )
    unavailable = FakeJudge(error=GenerationUnavailable("groq's rate limit was reached."))

    report = await evaluate_answers(
        golden,
        embedder=FakeEmbedder(),
        index=index,
        generators=[FakeGenerator()],
        rewriters=[FakeQueryRewriter()],
        judges=[unavailable],
        top_k=2,
        min_score=0.01,
        label="fake",
    )

    assert report.errors == 0
    assert report.unjudged == 2
    assert report.answered == 1.0
    assert report.faithfulness is None  # nothing was judged
    assert report.relevance is None
    assert [r.judge_error for r in report.results] == [
        "Every answer judging provider is unavailable right now. "
        "fake: groq's rate limit was reached."
    ] * 2


async def test_a_question_whose_answer_providers_all_fail_is_left_out_and_the_rest_go_on(
    index: ChunkIndex,
) -> None:
    golden = GoldenSet(
        corpus=CORPUS,
        questions=[
            _question("one", "Where does Qdrant keep embeddings?", "search-talk", 0, 15),
            _question("two", "Where does the dough rest overnight?", "bread-talk", 15, 30),
        ],
    )
    outage = FakeGenerator(error=GenerationUnavailable("gemini is overloaded."))

    report = await evaluate_answers(
        golden,
        embedder=FakeEmbedder(),
        index=index,
        generators=[outage],
        rewriters=[FakeQueryRewriter()],
        judges=[FakeJudge()],
        top_k=2,
        min_score=0.01,
        label="fake",
    )

    assert report.questions == 2
    assert report.errors == 2
    assert report.answered == 0.0  # no question left to average over
    assert [r.error for r in report.results] == [
        "Every answer provider is unavailable right now. fake: gemini is overloaded."
    ] * 2


async def test_candidate_questions_are_drafted_from_the_corpus_for_review() -> None:
    drafted = await draft_questions(CORPUS, drafters=[FakeDrafter()], per_source=1, language="tr")

    assert [q.id for q in drafted.questions] == ["search-talk-1", "bread-talk-1"]
    first = drafted.questions[0]
    assert first.question == "[tr] What about Qdrant keeps embeddings?"
    assert first.expected == [ExpectedPassage("search-talk", 0.0, 45.0)]
    assert not first.reviewed, "a human reviews it before it counts"


async def test_drafts_saved_and_loaded_keep_their_questions_and_review_state(
    tmp_path: Path,
) -> None:
    (tmp_path / "corpus.json").write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "key": s.key,
                        "title": s.title,
                        "language": s.language,
                        "segments": [
                            {
                                "start_seconds": g.start_seconds,
                                "end_seconds": g.end_seconds,
                                "text": g.text,
                            }
                            for g in s.segments
                        ],
                    }
                    for s in CORPUS.sources
                ]
            }
        ),
        encoding="utf-8",
    )
    drafted = await draft_questions(CORPUS, drafters=[FakeDrafter()], per_source=1, language="tr")

    save_golden_set(drafted, tmp_path / "candidates.json")
    loaded = load_golden_set(tmp_path / "candidates.json")

    assert loaded.questions == drafted.questions


def _retrieval_report(label: str, recall_at: dict[int, float], mrr: float) -> RetrievalReport:
    return RetrievalReport(
        label=label,
        top_k=max(recall_at),
        min_score=0.4,
        questions=13,
        skipped=0,
        recall_at=recall_at,
        mrr=mrr,
        results=[],
    )


def test_saved_reports_are_compared_side_by_side(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save_report(_retrieval_report("dense", {1: 0.5, 5: 0.75}, 0.6), tmp_path / "dense.json")
    save_report(
        _retrieval_report("hybrid", {1: 0.7, 3: 0.8, 5: 0.9}, 0.8), tmp_path / "hybrid.json"
    )

    code = main(["eval", "compare", str(tmp_path / "dense.json"), str(tmp_path / "hybrid.json")])

    assert code == 0
    assert capsys.readouterr().out == (
        "| Configuration | Questions | Recall@1 | Recall@3 | Recall@5 | MRR |\n"
        "|---|---|---|---|---|---|\n"
        "| dense | 13 | 0.500 | - | 0.750 | 0.600 |\n"
        "| hybrid | 13 | 0.700 | 0.800 | 0.900 | 0.800 |\n"
    )
