"""`echolens eval ...`: the evaluation commands, with the configured providers.

echolens eval retrieval   Recall@k and MRR on a golden set; with thresholds, a CI gate
echolens eval answers     the full local evaluation: faithfulness, relevance, latency
echolens eval corpus      write the archive's ready Sources as a corpus file
echolens eval draft       draft candidate questions over a corpus, for human review
echolens eval compare     a Markdown table comparing saved reports
"""

import argparse
import os
import re
from pathlib import Path

from echolens import db
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.embedders import build_embedder, embedding_model_name
from echolens.embedding import EmbeddingError
from echolens.evaluation.answers import evaluate_answers
from echolens.evaluation.archive_corpus import corpus_from_archive
from echolens.evaluation.drafting import ChatQuestionDrafter, draft_questions
from echolens.evaluation.golden import (
    GoldenSetError,
    load_corpus,
    load_golden_set,
    save_corpus,
    save_golden_set,
)
from echolens.evaluation.judging import ChatAnswerJudge
from echolens.evaluation.reports import (
    comparison_table,
    load_report,
    report_data,
    save_report,
)
from echolens.evaluation.retrieval import evaluate_retrieval, gate_failures
from echolens.generation import GenerationError
from echolens.generators import build_generators, build_rewriters, chat_clients
from echolens.rerankers import build_reranker
from echolens.reranking import RerankingError
from echolens.retrieval import Retriever

DEFAULT_GOLDEN_SET = Path("eval/seed/golden.json")


def add_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    evaluation = commands.add_parser("eval", help="evaluate retrieval and answer quality")
    kinds = evaluation.add_subparsers(dest="eval_command", required=True)

    retrieval = kinds.add_parser("retrieval", help="Recall@k and MRR on a golden set")
    _golden_and_retrieval_options(retrieval)
    retrieval.add_argument(
        "--recall-k", type=int, help="the k the Recall threshold applies to (default: top-k)"
    )
    retrieval.add_argument("--min-recall", type=float, help="fail below this Recall@k")
    retrieval.add_argument("--min-mrr", type=float, help="fail below this MRR")

    answers = kinds.add_parser("answers", help="faithfulness, relevance and latency")
    _golden_and_retrieval_options(answers)

    corpus = kinds.add_parser(
        "corpus", help="write the archive's ready Sources as a corpus file, to draft over"
    )
    corpus.add_argument("--out", type=Path, required=True, help="the corpus file to write")

    draft = kinds.add_parser("draft", help="draft candidate questions for human review")
    draft.add_argument("--corpus", type=Path, required=True, help="the corpus file")
    draft.add_argument("--out", type=Path, required=True, help="the candidates file to write")
    draft.add_argument("--language", default="tr", help="the questions' language (default tr)")
    draft.add_argument("--per-source", type=int, default=5, help="questions per Source")
    draft.add_argument(
        "--follow-ups", type=int, default=0, help="follow-up questions per Source (default 0)"
    )

    compare = kinds.add_parser("compare", help="compare saved reports as a Markdown table")
    compare.add_argument("reports", type=Path, nargs="+")


def _golden_and_retrieval_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--golden", type=Path, help=f"default: {DEFAULT_GOLDEN_SET}")
    parser.add_argument("--top-k", type=int, help="default: ECHOLENS_ASK_TOP_K")
    parser.add_argument("--min-score", type=float, help="default: ECHOLENS_ASK_MIN_SCORE")
    parser.add_argument(
        "--retrieval",
        choices=["dense", "hybrid"],
        help="search by meaning only, or by meaning and exact terms (default: ECHOLENS_RETRIEVAL)",
    )
    parser.add_argument(
        "--reranker",
        choices=["local", "none"],
        help="rerank the candidates found, or not (default: ECHOLENS_RERANKER)",
    )
    parser.add_argument("--label", help="the configuration's name in reports")
    parser.add_argument("--out", type=Path, help="save the report (JSON) here")


async def run(args: argparse.Namespace, settings: Settings) -> int:
    """Run an `echolens eval` command; its exit code."""
    try:
        if args.eval_command == "compare":
            print(comparison_table([load_report(p) for p in args.reports]), end="")
            return 0
        if args.eval_command == "corpus":
            return await _corpus(args, settings)
        if args.eval_command == "draft":
            return await _draft(args, settings)
        return await _evaluate(args, settings)
    except (GoldenSetError, EmbeddingError, RerankingError, GenerationError) as exc:
        print(f"Evaluation failed: {exc}")
        return 1


async def _evaluate(args: argparse.Namespace, settings: Settings) -> int:
    golden = load_golden_set(args.golden or _in_repository(DEFAULT_GOLDEN_SET))
    top_k = settings.ask_top_k if args.top_k is None else args.top_k
    if top_k < 1:
        raise GoldenSetError("--top-k must be at least 1.")
    min_score = settings.ask_min_score if args.min_score is None else args.min_score
    chosen = {"retrieval": args.retrieval, "reranker": args.reranker}
    settings = settings.model_copy(
        update={
            "ask_top_k": top_k,
            "ask_min_score": min_score,
            **{k: v for k, v in chosen.items() if v is not None},
        }
    )
    reranked = ", reranked" if settings.reranker != "none" else ""
    label = args.label or (
        f"{embedding_model_name(settings)}, {settings.retrieval}{reranked}, top {top_k}"
    )
    embedder = build_embedder(settings)
    # Its own collection per embedding model: evaluating never touches the archive's index.
    index = ChunkIndex(url=settings.qdrant_url, collection=_eval_collection(settings))
    retriever = Retriever.configured(
        settings, embedder=embedder, index=index, reranker=build_reranker(settings)
    )
    try:
        await index.drop()  # indexed afresh, as this EchoLens indexes
        if args.eval_command == "retrieval":
            report = await evaluate_retrieval(golden, retriever=retriever, label=label)
            print(comparison_table([report_data(report)]), end="")
            for result in report.results:
                if result.reciprocal_rank == 0:
                    print(f"Not found: {result.id}")
            if args.out:
                save_report(report, args.out)
            failures = gate_failures(
                report,
                k=top_k if args.recall_k is None else args.recall_k,
                min_recall=args.min_recall if args.min_recall is not None else 0.0,
                min_mrr=args.min_mrr if args.min_mrr is not None else 0.0,
            )
            for failure in failures:
                print(f"FAIL: {failure}")
            return 1 if failures else 0

        clients = chat_clients(settings)
        answers = await evaluate_answers(
            golden,
            retriever=retriever,
            generators=build_generators(settings),
            rewriters=build_rewriters(settings),
            judges=[ChatAnswerJudge(c) for c in clients],
            label=label,
        )
        print(comparison_table([report_data(answers)]), end="")
        for answered in answers.results:
            if answered.error:
                print(f"Error: {answered.id}: {answered.error}")
            if answered.judge_error:
                print(f"Not judged: {answered.id}: {answered.judge_error}")
        if args.out:
            save_report(answers, args.out)
        return 0
    finally:
        await index.close()


async def _corpus(args: argparse.Namespace, settings: Settings) -> int:
    pool = await db.create_pool(settings.database_url)
    try:
        corpus = await corpus_from_archive(pool)
    finally:
        await pool.close()
    save_corpus(corpus, args.out)
    print(f"Wrote {len(corpus.sources)} Sources into {args.out}.")
    return 0


async def _draft(args: argparse.Namespace, settings: Settings) -> int:
    corpus = load_corpus(args.corpus)
    drafted = await draft_questions(
        corpus,
        drafters=[ChatQuestionDrafter(c) for c in chat_clients(settings)],
        per_source=args.per_source,
        follow_ups_per_source=args.follow_ups,
        language=args.language,
        corpus_path=_relative_to(args.corpus, args.out.parent),
    )
    save_golden_set(drafted, args.out)
    print(
        f"Drafted {len(drafted.questions)} questions into {args.out}. Review each one, fix "
        'or delete it, and set "reviewed": true; only reviewed questions are evaluated.'
    )
    return 0


def _relative_to(path: Path, folder: Path) -> str:
    """`path` as a golden set file in `folder` names it: relative, or absolute when it is on
    another drive. Path arithmetic only: it touches no file."""
    try:
        return Path(os.path.relpath(path, folder)).as_posix()
    except ValueError:  # Windows: another drive
        return path.absolute().as_posix()


def _in_repository(path: Path) -> Path:
    """A repository path, from the repository or from `backend/`."""
    return path if path.exists() or not (Path("..") / path).exists() else Path("..") / path


def _eval_collection(settings: Settings) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", embedding_model_name(settings).lower()).strip("_")
    return f"echolens_eval_{slug}"
