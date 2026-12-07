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
