"""The transcription capability: audio in, timestamped Transcript Segments out."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Segment:
    start_seconds: float
    end_seconds: float
    text: str


@dataclass(frozen=True)
class Transcript:
    language: str | None
    segments: list[Segment]


class TranscriptionError(Exception):
    """A transcription failed for a reason worth showing to the user."""


class Transcriber(Protocol):
    """Turns an audio or video file into a timestamped Transcript."""

    async def transcribe(self, media_path: Path) -> Transcript: ...
