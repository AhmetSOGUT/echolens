"""Evaluation: retrieval quality on a golden question set (Recall@k, MRR), gated in CI; a full
local evaluation of answers (faithfulness, relevance, latency); drafting candidate questions
for human review; and comparing reports across retrieval configurations."""

from echolens.evaluation.answers import AnswerReport, AnswerResult, evaluate_answers
from echolens.evaluation.archive_corpus import corpus_from_archive
from echolens.evaluation.drafting import QuestionDrafter, draft_questions
from echolens.evaluation.golden import (
    Corpus,
    CorpusSource,
    ExpectedPassage,
    GoldenQuestion,
    GoldenSet,
    GoldenSetError,
    load_corpus,
    load_golden_set,
    save_corpus,
    save_golden_set,
)
from echolens.evaluation.judging import AnswerJudge, Judgement
from echolens.evaluation.reports import comparison_table, load_report, save_report
from echolens.evaluation.retrieval import (
    QuestionResult,
    RetrievalReport,
    evaluate_retrieval,
    gate_failures,
    index_corpus,
    recall_ks,
)

__all__ = [
    "AnswerJudge",
    "AnswerReport",
    "AnswerResult",
    "Corpus",
    "CorpusSource",
    "ExpectedPassage",
    "GoldenQuestion",
    "GoldenSet",
    "GoldenSetError",
    "Judgement",
    "QuestionDrafter",
    "QuestionResult",
    "RetrievalReport",
    "comparison_table",
    "corpus_from_archive",
    "draft_questions",
    "evaluate_answers",
    "evaluate_retrieval",
    "gate_failures",
    "index_corpus",
    "load_corpus",
    "load_golden_set",
    "load_report",
    "recall_ks",
    "save_corpus",
    "save_golden_set",
    "save_report",
]
