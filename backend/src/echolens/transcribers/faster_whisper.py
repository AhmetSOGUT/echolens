"""Local Whisper via faster-whisper (CTranslate2). Needs the `local` extra."""

import threading
from pathlib import Path
from typing import Any

import anyio

from echolens.providers import ServedBy
from echolens.transcription import (
    Transcript,
    TranscriptionError,
    TranscriptionUnavailable,
    TranscriptSegment,
)


class FasterWhisperTranscriber:
    """Loads the model on first use and keeps it in memory."""

    def __init__(self, *, model: str, device: str = "auto", compute_type: str = "default") -> None:
        self._model_name = model
        self._device = device
        self._compute_type = compute_type
        self._model: Any = None
        self._lock = threading.Lock()
        self.max_file_bytes: int | None = None  # local files of any size

    @property
    def served_by(self) -> ServedBy:
        return ServedBy("faster-whisper", self._model_name)

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise TranscriptionUnavailable(
                        "faster-whisper is not installed. Install the `local` extra."
                    ) from exc
                self._model = WhisperModel(
                    self._model_name, device=self._device, compute_type=self._compute_type
                )
            return self._model

    def _transcribe_sync(self, media_path: Path) -> Transcript:
        model = self._load()
        try:
            segments, info = model.transcribe(str(media_path), vad_filter=True)
            collected = [
                TranscriptSegment(float(s.start), float(s.end), s.text.strip())
                for s in segments
                if s.text.strip()
            ]
        except Exception as exc:  # PyAV raises a variety of decoding errors
            raise TranscriptionError("The file could not be decoded as audio.") from exc
        return Transcript(language=info.language, segments=collected)

    async def transcribe(self, media_path: Path) -> Transcript:
        return await anyio.to_thread.run_sync(self._transcribe_sync, media_path)
