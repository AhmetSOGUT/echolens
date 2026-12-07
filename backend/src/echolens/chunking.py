"""The chunker: groups Transcript Segments into time-bounded, sentence-aware chunks."""

from collections.abc import Sequence
from dataclasses import dataclass

from echolens.transcription import TranscriptSegment

_SENTENCE_ENDINGS = (".", "!", "?", "…", '."', '?"', '!"')


@dataclass(frozen=True)
class Chunk:
    """A stretch of a Source's transcript, retrieved and cited as one unit."""

    start_seconds: float
    end_seconds: float
    text: str


def chunk_transcript(
    segments: Sequence[TranscriptSegment],
    *,
    target_seconds: float = 45.0,
    max_seconds: float = 90.0,
    overlap_segments: int = 1,
) -> list[Chunk]:
    """Group segments into chunks of about `target_seconds`.

    A chunk closes at the first sentence end once it reaches `target_seconds`, and in any
    case once it reaches `max_seconds`. The next chunk repeats the last `overlap_segments`
    segments, so a thought cut at a boundary is still retrievable whole. Chunk Timestamps
    are always segment boundaries.
    """
    chunks: list[Chunk] = []
    current: list[TranscriptSegment] = []
    new_in_current = 0  # segments not already emitted as another chunk's tail

    def close() -> None:
        chunks.append(
            Chunk(
                start_seconds=current[0].start_seconds,
                end_seconds=current[-1].end_seconds,
                text=" ".join(s.text for s in current),
            )
        )

    for segment in segments:
        current.append(segment)
        new_in_current += 1
        duration = current[-1].end_seconds - current[0].start_seconds
        ends_sentence = segment.text.rstrip().endswith(_SENTENCE_ENDINGS)
        if duration >= max_seconds or (duration >= target_seconds and ends_sentence):
            close()
            keep = min(overlap_segments, len(current) - 1)
            current = current[len(current) - keep :] if keep > 0 else []
            new_in_current = 0

    if new_in_current:
        close()
    return chunks
