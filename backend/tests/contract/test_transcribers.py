"""Contract tests against real transcription providers.

Opt-in (`uv run pytest -m contract`): they download models or spend free-tier quota.
"""

import os
from pathlib import Path

import pytest

from echolens.transcribers.faster_whisper import FasterWhisperTranscriber
from echolens.transcribers.groq import GroqWhisperTranscriber
from echolens.transcription import Transcriber

pytestmark = pytest.mark.contract

# Spoken: "Retrieval augmented generation grounds answers in your own documents."
SPEECH = Path(__file__).parent.parent / "fixtures" / "retrieval.wav"


async def _assert_transcribes_speech(transcriber: Transcriber) -> None:
    transcript = await transcriber.transcribe(SPEECH)

    assert transcript.language == "en"
    text = " ".join(s.text for s in transcript.segments).lower()
    assert "retrieval" in text and "documents" in text
    assert transcript.segments[0].start_seconds >= 0
    assert all(s.end_seconds > s.start_seconds for s in transcript.segments)


async def test_faster_whisper_transcribes_speech_with_timestamps() -> None:
    await _assert_transcribes_speech(FasterWhisperTranscriber(model="tiny", device="cpu"))


@pytest.mark.skipif(not os.environ.get("ECHOLENS_GROQ_API_KEY"), reason="needs a Groq API key")
async def test_groq_whisper_transcribes_speech_with_timestamps() -> None:
    await _assert_transcribes_speech(
        GroqWhisperTranscriber(
            api_key=os.environ["ECHOLENS_GROQ_API_KEY"], model="whisper-large-v3-turbo"
        )
    )
