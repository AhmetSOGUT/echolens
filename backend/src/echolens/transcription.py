"""The transcription capability: audio in, timestamped Transcript Segments out."""

import logging
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import anyio
import anyio.to_thread

from echolens.audio import OPUS_BYTES_PER_SECOND, split_audio
from echolens.providers import ProvidersExhausted, ProviderUnavailable, ServedBy, first_available

log = logging.getLogger(__name__)

# Parts are at most this long, so a recording is cut in few places (mid-sentence cuts can
# cost a word or two).
MAX_PART_SECONDS = 20 * 60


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


class TranscriptionUnavailable(TranscriptionError, ProviderUnavailable):
    """The provider's rate limit or quota was hit, or it isn't set up; the next provider in
    the chain is tried."""


class Transcriber(Protocol):
    """Turns an audio or video file into a timestamped Transcript. Raises
    TranscriptionUnavailable when it can't serve right now."""

    @property
    def served_by(self) -> ServedBy: ...

    # The largest file the provider accepts, or None when it has no limit.
    max_file_bytes: int | None

    async def transcribe(self, media_path: Path) -> Transcript: ...


def parts_dir_for(media_path: Path) -> Path:
    """Where `transcribe_recording` writes a recording's parts while it runs."""
    return media_path.with_name(f"{media_path.name}.parts")


async def transcribe_recording(transcribers: Sequence[Transcriber], media_path: Path) -> Transcript:
    """Transcribe a recording of any length with the first transcriber in the chain that is
    available. One that becomes unavailable part-way hands the whole recording on to the
    next."""
    try:
        transcript, served_by = await first_available(
            "transcription", transcribers, lambda t: _transcribe_with(t, media_path)
        )
    except ProvidersExhausted as exc:
        raise TranscriptionError(str(exc)) from exc
    log.info("transcribed %s with %s (%s)", media_path.name, served_by.provider, served_by.model)
    return transcript


async def _transcribe_with(transcriber: Transcriber, media_path: Path) -> Transcript:
    """Transcribe a recording of any length with one transcriber.

    A file over the transcriber's upload limit is re-encoded into small Opus parts next to
    it, transcribed part by part, and the parts' Transcript Segments are shifted back onto
    the recording's timeline. The parts are deleted afterwards.
    """
    limit = transcriber.max_file_bytes
    if limit is None or (await anyio.Path(media_path).stat()).st_size <= limit:
        return await transcriber.transcribe(media_path)

    # Opus is close to constant bit rate; keep a fifth of the limit spare for container
    # overhead and bit rate swings.
    part_seconds = min(MAX_PART_SECONDS, 0.8 * limit / OPUS_BYTES_PER_SECOND)
    parts_dir = parts_dir_for(media_path)
    await anyio.Path(parts_dir).mkdir(exist_ok=True)
    try:
        try:
            parts = await anyio.to_thread.run_sync(
                lambda: split_audio(media_path, parts_dir, part_seconds=part_seconds)
            )
        except Exception as exc:  # PyAV raises a variety of decoding errors
            raise TranscriptionError("The audio could not be decoded.") from exc

        language: str | None = None
        segments: list[TranscriptSegment] = []
        for part in parts:
            transcript = await transcriber.transcribe(part.path)
            language = language or transcript.language
            segments += [
                TranscriptSegment(
                    s.start_seconds + part.offset_seconds,
                    s.end_seconds + part.offset_seconds,
                    s.text,
                )
                for s in transcript.segments
            ]
        return Transcript(language=language, segments=segments)
    finally:
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(parts_dir, ignore_errors=True))


def format_timestamp(total_seconds: float) -> str:
    """`m:ss`, or `h:mm:ss` from an hour on."""
    seconds = int(total_seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
