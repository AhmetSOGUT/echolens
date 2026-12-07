"""Re-encoding audio into small parts, for providers that limit the upload size."""

from contextlib import suppress
from dataclasses import dataclass
from fractions import Fraction
from itertools import chain
from pathlib import Path
from typing import Any

# Whisper hears 16 kHz mono; Opus at 32 kbit/s keeps speech clear at about 0.24 MB a minute.
_SAMPLE_RATE = 16_000
_BIT_RATE = 32_000
OPUS_BYTES_PER_SECOND = _BIT_RATE // 8
# libopus encodes 20 ms frames.
_FRAME_SAMPLES = _SAMPLE_RATE // 50


@dataclass(frozen=True)
class AudioPart:
    path: Path
    offset_seconds: float  # where the part starts in the original recording


class _PartWriter:
    """One Ogg/Opus part file."""

    def __init__(self, path: Path) -> None:
        import av

        self.path = path
        self.samples = 0
        self._container: Any = av.open(str(path), "w", format="ogg")
        self._stream: Any = self._container.add_stream("libopus", rate=_SAMPLE_RATE)
        self._stream.bit_rate = _BIT_RATE
        self._stream.layout = "mono"

    def write(self, frame: Any) -> None:
        frame.pts = self.samples
        frame.time_base = Fraction(1, _SAMPLE_RATE)
        for packet in self._stream.encode(frame):
            self._container.mux(packet)
        self.samples += frame.samples

    def close(self) -> None:
        for packet in self._stream.encode(None):
            self._container.mux(packet)
        self._container.close()


def split_audio(source: Path, out_dir: Path, *, part_seconds: float) -> list[AudioPart]:
    """Re-encode `source` as mono 16 kHz Opus parts of at most `part_seconds` each, written to
    `out_dir`. Blocking: run it in a thread. On failure no part is left behind."""
    import av

    part_samples = int(part_seconds * _SAMPLE_RATE)
    parts: list[AudioPart] = []
    writer: _PartWriter | None = None
    total_samples = 0

    def start_part() -> _PartWriter:
        path = out_dir / f"{source.stem}.part{len(parts):03d}.ogg"
        parts.append(AudioPart(path, total_samples / _SAMPLE_RATE))
        return _PartWriter(path)

    try:
        with av.open(str(source)) as recording:
            resampler = av.AudioResampler(
                format="s16", layout="mono", rate=_SAMPLE_RATE, frame_size=_FRAME_SAMPLES
            )
            # Frame by frame: a long recording is never held in memory. `None` flushes the
            # resampler once decoding ends.
            frames = chain.from_iterable(
                resampler.resample(frame) for frame in chain(recording.decode(audio=0), [None])
            )
            for frame in frames:
                if writer is None or writer.samples >= part_samples:
                    if writer is not None:
                        writer.close()
                    writer = start_part()
                writer.write(frame)
                total_samples += frame.samples
        if writer is not None:
            writer.close()
            writer = None
    except BaseException:
        if writer is not None:
            with suppress(Exception):
                writer.close()
        for part in parts:
            part.path.unlink(missing_ok=True)
        raise
    return parts
