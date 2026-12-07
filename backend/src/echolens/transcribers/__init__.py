"""Transcription providers behind the `Transcriber` interface."""

from echolens.config import Settings
from echolens.transcription import Transcriber


def build_transcriber(settings: Settings) -> Transcriber:
    """The transcriber selected by `ECHOLENS_TRANSCRIBER`."""
    if settings.transcriber == "groq":
        from echolens.transcribers.groq import GroqWhisperTranscriber

        if not settings.groq_api_key:
            raise ValueError("ECHOLENS_GROQ_API_KEY is required when ECHOLENS_TRANSCRIBER=groq")
        return GroqWhisperTranscriber(
            api_key=settings.groq_api_key, model=settings.groq_whisper_model
        )

    from echolens.transcribers.faster_whisper import FasterWhisperTranscriber

    return FasterWhisperTranscriber(
        model=settings.faster_whisper_model,
        device=settings.faster_whisper_device,
        compute_type=settings.faster_whisper_compute_type,
    )
