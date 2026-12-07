"""The transcription capability: audio in, timestamped Transcript Segments out."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class TranscriptSegment:
    start_seconds: float
    end_seconds: float
    text: str


@dataclass(frozen=True)
class Transcript:
    language: str | None  # ISO 639-1 code, when the provider reports one we recognise
    segments: list[TranscriptSegment]


class TranscriptionError(Exception):
    """A transcription failed for a reason worth showing to the user."""


class TranscriptionRateLimited(TranscriptionError):
    """The provider's rate limit or quota was hit; another provider may still work."""


class Transcriber(Protocol):
    """Turns an audio or video file into a timestamped Transcript."""

    async def transcribe(self, media_path: Path) -> Transcript: ...


def format_timestamp(total_seconds: float) -> str:
    """`m:ss`, or `h:mm:ss` from an hour on."""
    seconds = int(total_seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
