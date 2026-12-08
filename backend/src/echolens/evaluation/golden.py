"""The golden question set format: questions with the passages that answer them, over a corpus
of transcripts. Both are JSON files; see eval/README.md.

A corpus holds transcripts rather than recordings, so an evaluation needs no transcription,
and is the same on every run."""

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from echolens.rewriting import ConversationTurn
from echolens.transcription import TranscriptSegment

# Corpus Sources are indexed under ids derived from their keys, stable across runs.
_SOURCE_NAMESPACE = uuid.UUID("3b5d7f0e-2c4a-4e8b-9d61-a7f2c0e9b415")


class GoldenSetError(Exception):
    """A golden set or corpus file can't be read, or refers to something that isn't there."""


@dataclass(frozen=True)
class CorpusSource:
    key: str  # how golden questions refer to it, e.g. "vector-search-talk"
    title: str
    language: str
    segments: list[TranscriptSegment]
    hosts: list[str] = field(default_factory=list)
    guests: list[str] = field(default_factory=list)

    @property
    def id(self) -> uuid.UUID:
        return uuid.uuid5(_SOURCE_NAMESPACE, self.key)


@dataclass(frozen=True)
class Corpus:
    sources: list[CorpusSource]

    def keys_by_id(self) -> dict[uuid.UUID, str]:
        """Each Source's key, by the id it is indexed under."""
        return {source.id: source.key for source in self.sources}

    def source(self, key: str) -> CorpusSource:
        for source in self.sources:
            if source.key == key:
                return source
        raise GoldenSetError(f"The corpus has no Source {key!r}.")


@dataclass(frozen=True)
class ExpectedPassage:
    """Where an answer is: a time range in a corpus Source. A retrieved chunk overlapping it
    found it."""

    source: str  # the CorpusSource's key
    start_seconds: float
    end_seconds: float

    def found_by(self, source: str, start_seconds: float, end_seconds: float) -> bool:
        """Whether a retrieved or cited stretch of `source` overlaps this passage."""
        return (
            source == self.source
            and start_seconds < self.end_seconds
            and self.start_seconds < end_seconds
        )


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    question: str
    expected: list[ExpectedPassage]
    # Earlier turns, oldest first: the question is a follow-up to them.
    history: list[ConversationTurn] = field(default_factory=list)
    # A follow-up as a standalone query: what retrieval-only evaluation searches for, so it
    # needs no language model to rewrite the follow-up.
    standalone: str | None = None
    # Drafted questions start unreviewed; only reviewed ones are evaluated.
    reviewed: bool = True

    @property
    def query(self) -> str:
        """What retrieval searches for."""
        return self.standalone or self.question


@dataclass(frozen=True)
class GoldenSet:
    corpus: Corpus
    questions: list[GoldenQuestion]
    # The corpus file, as written in the golden set file: relative to it.
    corpus_path: str = "corpus.json"


def load_golden_set(path: Path) -> GoldenSet:
    """A golden set file and the corpus file it names, checked against each other."""
    data = _read_json(path)
    corpus_path = str(data.get("corpus", "corpus.json"))
    corpus = load_corpus(path.parent / corpus_path)
    try:
        questions = [_question(q) for q in data["questions"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise GoldenSetError(f"{path} has an unreadable question: {exc}") from exc
    golden = GoldenSet(corpus=corpus, questions=questions, corpus_path=corpus_path)
    _check(golden, path)
    return golden


def load_corpus(path: Path) -> Corpus:
    data = _read_json(path)
    try:
        return Corpus(
            sources=[
                CorpusSource(
                    key=s["key"],
                    title=s["title"],
                    language=s["language"],
                    segments=[
                        TranscriptSegment(
                            float(seg["start_seconds"]), float(seg["end_seconds"]), seg["text"]
                        )
                        for seg in s["segments"]
                    ],
                    hosts=list(s.get("hosts", [])),
                    guests=list(s.get("guests", [])),
                )
                for s in data["sources"]
            ]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise GoldenSetError(f"{path} has an unreadable Source: {exc}") from exc


def save_golden_set(golden: GoldenSet, path: Path) -> None:
    """Write the golden set's questions; its corpus file is left as it is."""
    data = {
        "corpus": golden.corpus_path,
        "questions": [_question_json(q) for q in golden.questions],
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_corpus(corpus: Corpus, path: Path) -> None:
    """Write a corpus file, as `load_corpus` reads it."""
    data = {
        "sources": [
            {
                "key": s.key,
                "title": s.title,
                "language": s.language,
                "hosts": s.hosts,
                "guests": s.guests,
                "segments": [asdict(segment) for segment in s.segments],
            }
            for s in corpus.sources
        ]
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise GoldenSetError(f"{path} can't be read: {exc.strerror}.") from exc
    except json.JSONDecodeError as exc:
        raise GoldenSetError(f"{path} isn't valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GoldenSetError(f"{path} should hold a JSON object.")
    return data


def _question(data: dict[str, Any]) -> GoldenQuestion:
    return GoldenQuestion(
        id=str(data["id"]),
        question=str(data["question"]),
        expected=[
            ExpectedPassage(str(e["source"]), float(e["start_seconds"]), float(e["end_seconds"]))
            for e in data["expected"]
        ],
        history=[
            ConversationTurn(str(t["question"]), str(t["answer"])) for t in data.get("history", [])
        ],
        standalone=data.get("standalone"),
        reviewed=bool(data.get("reviewed", True)),
    )


def _question_json(question: GoldenQuestion) -> dict[str, Any]:
    data = asdict(question)
    if not question.history:
        del data["history"]
    if question.standalone is None:
        del data["standalone"]
    return data


def _check(golden: GoldenSet, path: Path) -> None:
    ids = [q.id for q in golden.questions]
    if duplicates := sorted({i for i in ids if ids.count(i) > 1}):
        raise GoldenSetError(f"{path} repeats question ids: {', '.join(duplicates)}.")
    for question in golden.questions:
        if not question.expected:
            raise GoldenSetError(f"Question {question.id} expects no passage.")
        if question.history and question.standalone is None:
            raise GoldenSetError(
                f"Question {question.id} is a follow-up without a standalone form."
            )
        for passage in question.expected:
            source = golden.corpus.source(passage.source)
            end = source.segments[-1].end_seconds if source.segments else 0.0
            if not 0 <= passage.start_seconds < passage.end_seconds <= end:
                raise GoldenSetError(
                    f"Question {question.id} expects {passage.source} "
                    f"{passage.start_seconds:g}-{passage.end_seconds:g}s, outside the "
                    f"transcript (0-{end:g}s)."
                )
