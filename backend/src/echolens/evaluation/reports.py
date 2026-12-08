"""Evaluation reports as files: saved as JSON, compared as Markdown tables (the README's
evaluation table)."""

import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from echolens.evaluation.answers import AnswerReport
from echolens.evaluation.golden import GoldenSetError
from echolens.evaluation.retrieval import RetrievalReport

_NONE = "-"


def report_data(report: RetrievalReport | AnswerReport) -> dict[str, Any]:
    """The report as saved, and as `comparison_table` takes it."""
    kind = "retrieval" if isinstance(report, RetrievalReport) else "answers"
    return {"kind": kind, **asdict(report)}


def save_report(report: RetrievalReport | AnswerReport, path: Path) -> None:
    data = report_data(report)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_report(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GoldenSetError(f"{path} isn't a readable report: {exc}") from exc
    if not isinstance(data, dict) or data.get("kind") not in ("retrieval", "answers"):
        raise GoldenSetError(f"{path} isn't an evaluation report.")
    return data


def comparison_table(reports: Sequence[dict[str, Any]]) -> str:
    """One Markdown table per kind of report, a row per report, in the given order."""
    tables = []
    retrieval = [r for r in reports if r["kind"] == "retrieval"]
    answers = [r for r in reports if r["kind"] == "answers"]
    if retrieval:
        tables.append(_retrieval_table(retrieval))
    if answers:
        tables.append(_answers_table(answers))
    return "\n".join(tables)


def _retrieval_table(reports: Sequence[dict[str, Any]]) -> str:
    # JSON keeps Recall@k's k as a string.
    ks = sorted({int(k) for r in reports for k in r["recall_at"]})
    header = ["Configuration", "Questions", *(f"Recall@{k}" for k in ks), "MRR"]
    rows = [
        [
            r["label"],
            str(r["questions"]),
            *(_number(r["recall_at"].get(str(k), r["recall_at"].get(k))) for k in ks),
            _number(r["mrr"]),
        ]
        for r in reports
    ]
    return _table(header, rows)


def _answers_table(reports: Sequence[dict[str, Any]]) -> str:
    header = [
        "Configuration",
        "Questions",
        "Errors",
        "Not judged",
        "Answered",
        "Faithfulness",
        "Relevance",
        "Cites expected",
        "Latency (mean)",
        "Latency (p95)",
        "First token (mean)",
    ]
    rows = [
        [
            r["label"],
            str(r["questions"]),
            str(r["errors"]),
            str(r["unjudged"]),
            _number(r["answered"]),
            _number(r["faithfulness"]),
            _number(r["relevance"]),
            _number(r["cited_expected"]),
            _seconds(r["latency_mean_seconds"]),
            _seconds(r["latency_p95_seconds"]),
            _seconds(r["first_token_mean_seconds"]),
        ]
        for r in reports
    ]
    return _table(header, rows)


def _table(header: list[str], rows: list[list[str]]) -> str:
    separator = "|" + "---|" * len(header) + "\n"
    lines = [f"| {' | '.join(cells)} |\n" for cells in (header, *rows)]
    return lines[0] + separator + "".join(lines[1:])


def _number(value: float | None) -> str:
    return _NONE if value is None else f"{value:.3f}"


def _seconds(value: float) -> str:
    return f"{value:.2f} s"
