from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Transcription
    transcriber: Literal["faster-whisper", "groq"] = "faster-whisper"
    groq_api_key: str | None = None
    groq_whisper_model: str = "whisper-large-v3-turbo"
    faster_whisper_model: str = "small"
    faster_whisper_device: str = "auto"
    faster_whisper_compute_type: str = "default"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"
