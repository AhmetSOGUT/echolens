"""The Groq transcriber against a fake Groq API (no network)."""

import json
import math
import struct
import wave
from pathlib import Path

import httpx
import pytest

from echolens.transcribers.groq import GroqWhisperTranscriber
from echolens.transcription import TranscriptionUnavailable

SAMPLE_RATE = 16_000


def _tone(path: Path, seconds: int) -> Path:
    """A mono 16-bit WAV of a 440 Hz tone."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE)))
                for i in range(seconds * SAMPLE_RATE)
            )
        )
    return path


class FakeGroq:
    """Answers every transcription request with the same one-segment transcript."""

    def __init__(self) -> None:
        self.uploads: list[int] = []  # request body sizes

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.uploads.append(len(request.content))
        body = {
            "language": "english",
            "segments": [{"start": 1.0, "end": 4.0, "text": " part 1 "}],
        }
        return httpx.Response(200, content=json.dumps(body))


def _transcriber(groq: FakeGroq) -> GroqWhisperTranscriber:
    return GroqWhisperTranscriber(
        api_key="test-key",
        model="whisper-large-v3-turbo",
        transport=httpx.MockTransport(groq.handle),
    )


async def test_a_file_within_the_upload_limit_is_sent_in_one_request(tmp_path: Path) -> None:
    groq = FakeGroq()
    audio = _tone(tmp_path / "short.wav", seconds=3)

    transcript = await _transcriber(groq).transcribe(audio)

    assert len(groq.uploads) == 1
    assert transcript.language == "en"
    assert [(s.start_seconds, s.end_seconds, s.text) for s in transcript.segments] == [
        (1.0, 4.0, "part 1")
    ]


async def test_groq_without_an_api_key_is_unavailable(tmp_path: Path) -> None:
    """So the next transcriber in the chain takes the recording."""
    transcriber = GroqWhisperTranscriber(api_key=None, model="whisper-large-v3-turbo")

    with pytest.raises(TranscriptionUnavailable, match="ECHOLENS_GROQ_API_KEY"):
        await transcriber.transcribe(_tone(tmp_path / "talk.wav", 1))


async def test_groq_over_its_rate_limit_is_unavailable_until_it_resets(tmp_path: Path) -> None:
    transcriber = GroqWhisperTranscriber(
        api_key="test-key",
        model="whisper-large-v3-turbo",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(429, headers={"retry-after": "900"})
        ),
    )

    with pytest.raises(TranscriptionUnavailable) as error:
        await transcriber.transcribe(_tone(tmp_path / "talk.wav", 1))
    assert error.value.retry_after_seconds == 900


async def test_an_overloaded_groq_is_unavailable(tmp_path: Path) -> None:
    transcriber = GroqWhisperTranscriber(
        api_key="test-key",
        model="whisper-large-v3-turbo",
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    )

    with pytest.raises(TranscriptionUnavailable, match="overloaded"):
        await transcriber.transcribe(_tone(tmp_path / "talk.wav", 1))
