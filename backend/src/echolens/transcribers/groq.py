"""Groq-hosted Whisper (free tier: ~8 h of audio/day, 25 MB per file).

Longer recordings reach it in parts: see `echolens.transcription.transcribe_recording`.
"""

from pathlib import Path
from typing import Any

import anyio
import httpx

from echolens.providers import ServedBy, retry_after
from echolens.transcription import (
    Transcript,
    TranscriptionError,
    TranscriptionUnavailable,
    TranscriptSegment,
)

API_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MAX_FILE_BYTES = 25 * 1024 * 1024

# Groq's verbose_json reports languages by name; EchoLens stores ISO 639-1 codes.
_LANGUAGE_CODES = {
    "english": "en",
    "turkish": "tr",
    "german": "de",
    "french": "fr",
    "spanish": "es",
    "italian": "it",
    "portuguese": "pt",
    "dutch": "nl",
    "russian": "ru",
    "arabic": "ar",
    "japanese": "ja",
    "chinese": "zh",
    "korean": "ko",
}


def _language_code(name: str | None) -> str | None:
    if not name:
        return None
    return _LANGUAGE_CODES.get(name.lower())


class GroqWhisperTranscriber:
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 600,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake Groq
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._transport = transport
        self.max_file_bytes: int | None = MAX_FILE_BYTES

    @property
    def served_by(self) -> ServedBy:
        return ServedBy("groq", self._model)

    async def transcribe(self, media_path: Path) -> Transcript:
        if not self._api_key:
            raise TranscriptionUnavailable("Groq needs an API key: set ECHOLENS_GROQ_API_KEY.")
        audio = await anyio.Path(media_path).read_bytes()
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(
                    API_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    data={
                        "model": self._model,
                        "response_format": "verbose_json",
                        "timestamp_granularities[]": "segment",
                    },
                    files={"file": (media_path.name, audio)},
                )
        except httpx.HTTPError as exc:
            raise TranscriptionError(f"Could not reach Groq: {type(exc).__name__}.") from exc

        if response.status_code == 413:
            raise TranscriptionError("The file is larger than Groq's 25 MB upload limit.")
        if response.status_code in (429, 503):
            raise TranscriptionUnavailable(
                "Groq's rate limit or quota was reached."
                if response.status_code == 429
                else "Groq is overloaded.",
                retry_after_seconds=retry_after(response),
            )
        if response.status_code >= 400:
            raise TranscriptionError(f"Groq rejected the file (HTTP {response.status_code}).")

        body: dict[str, Any] = response.json()
        return Transcript(
            language=_language_code(body.get("language")),
            segments=[
                TranscriptSegment(float(s["start"]), float(s["end"]), str(s["text"]).strip())
                for s in body.get("segments", [])
                if str(s["text"]).strip()
            ],
        )
