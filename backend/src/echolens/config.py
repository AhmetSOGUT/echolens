from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from echolens.licensing import LicensePolicy


class Settings(BaseSettings):
    """Runtime configuration, read from `ECHOLENS_*` environment variables (or a `.env` file)."""

    model_config = SettingsConfigDict(
        env_prefix="ECHOLENS_", env_file=(".env", "../.env"), extra="ignore"
    )

    database_url: str = "postgresql://echolens:echolens@localhost:5433/echolens"
    qdrant_url: str = "http://localhost:6333"
    redis_url: str = "redis://localhost:6379/0"
    dependency_timeout_seconds: float = 2.0
    cors_origins: list[str] = ["http://localhost:3000"]

    # Ingestion
    data_dir: Path = Path("data")
    queue_name: str = "echolens:ingestion"
    max_upload_bytes: int = 2 * 1024**3
    max_video_seconds: float = 4 * 60 * 60  # longer YouTube videos are rejected
    # Keep each Source's audio after transcription (in `kept_audio_dir`), e.g. to
    # re-transcribe it later with a better model. The original file is kept as it is (an
    # upload may be a video). Off: it is deleted once transcribed.
    keep_audio: bool = False
    # Which YouTube videos may be ingested, checked per video: "warn" ingests every video and
    # warns about those that aren't Creative Commons; "cc-only" (the public demo) refuses them.
    license_policy: LicensePolicy = "warn"

    # Transcription
    transcriber: Literal["faster-whisper", "groq"] = "faster-whisper"
    groq_api_key: str | None = None
    groq_whisper_model: str = "whisper-large-v3-turbo"
    faster_whisper_model: str = "small"
    faster_whisper_device: str = "auto"
    faster_whisper_compute_type: str = "default"

    # Indexing and retrieval
    qdrant_collection: str = "echolens_chunks"
    embedding_model: str = "BAAI/bge-m3"
    model_cache_dir: Path | None = None  # where local models are downloaded; Docker: /models
    ask_top_k: int = 8
    ask_min_score: float = 0.4  # bge-m3 cosine similarity below this counts as irrelevant
    # How many of the conversation's last turns a follow-up is rewritten with.
    ask_history_turns: int = 3

    # Answer generation (Groq free tier; uses ECHOLENS_GROQ_API_KEY)
    generator_model: str = "openai/gpt-oss-120b"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def kept_audio_dir(self) -> Path:
        """Where audio is kept when `keep_audio` is on, named by Source id."""
        return self.data_dir / "audio"
