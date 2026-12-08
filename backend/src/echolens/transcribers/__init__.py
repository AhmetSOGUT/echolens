"""Transcription providers behind the `Transcriber` interface, as an ordered chain."""

from echolens.config import Settings
from echolens.transcription import Transcriber


def build_transcribers(settings: Settings) -> list[Transcriber]:
    """One transcriber per provider in `ECHOLENS_TRANSCRIPTION_CHAIN`, in its order."""
    transcribers: list[Transcriber] = []
    for name in dict.fromkeys(settings.transcription_chain):
        if name == "groq":
            from echolens.transcribers.groq import GroqWhisperTranscriber

            transcribers.append(
                GroqWhisperTranscriber(
                    api_key=settings.groq_api_key, model=settings.groq_whisper_model
                )
            )
        else:
            from echolens.transcribers.faster_whisper import FasterWhisperTranscriber

            transcribers.append(
                FasterWhisperTranscriber(
                    model=settings.faster_whisper_model,
                    device=settings.faster_whisper_device,
                    compute_type=settings.faster_whisper_compute_type,
                )
            )
    return transcribers
