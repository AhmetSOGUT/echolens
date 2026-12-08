import warnings
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from echolens.licensing import LicensePolicy

TranscriptionProvider = Literal["faster-whisper", "groq"]
GenerationProvider = Literal["groq", "gemini", "openrouter", "ollama"]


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

    # The public demo (docs/adr/0007-public-demo-mode.md).
    # Refuse every request that could change the archive; browsing and asking still work.
    read_only: bool = False
    # How many questions each client may ask per minute; 0: unlimited.
    ask_rate_limit: int = 0
    # How many proxies in front of the API append the address they saw to X-Forwarded-For
    # (a hosting platform's proxy: 1). Clients are told apart by the address the outermost
    # one saw; with 0 the header is ignored, as anyone can send one.
    trusted_proxies: int = 0
    # Questions the UI suggests, a JSON list: e.g. ["Hibrit arama nedir?", "What is RAG?"]
    example_questions: list[str] = []

    # Provider chains, comma-separated, tried in order: when a provider's rate limit or quota
    # is hit, or it isn't set up (no API key), the next one takes over.
    transcription_chain: Annotated[list[TranscriptionProvider], NoDecode] = ["faster-whisper"]
    # Answers, follow-up rewriting and speaker names.
    generation_chain: Annotated[list[GenerationProvider], NoDecode] = [
        "groq",
        "gemini",
        "openrouter",
    ]

    # The Hardware Profile `echolens setup` last wrote (its settings follow from it).
    hardware_profile: str | None = None

    # Providers' keys and models
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-flash-lite-latest"
    openrouter_api_key: str | None = None
    openrouter_model: str = "openai/gpt-oss-120b:free"
    # Ollama: local models, no key (the gpu-8gb+ profile). Docker reaches the host's Ollama.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"

    # Transcription
    groq_whisper_model: str = "whisper-large-v3-turbo"
    faster_whisper_model: str = "small"
    faster_whisper_device: str = "auto"
    faster_whisper_compute_type: str = "default"

    # Indexing and retrieval
    qdrant_collection: str = "echolens_chunks"
    # "local": bge-m3 on this machine (`embedding_model`); "gemini": Google's API (free tier,
    # `gemini_embedding_model`). Not a chain: switching needs a re-index (see ADR 0003).
    embedder: Literal["local", "gemini"] = "local"
    embedding_model: str = "BAAI/bge-m3"
    gemini_embedding_model: str = "gemini-embedding-001"
    model_cache_dir: Path | None = None  # where local models are downloaded; Docker: /models
    # "hybrid": by meaning (dense vectors) and exact terms (sparse, BM25-style vectors),
    # fused with Reciprocal Rank Fusion; "dense": by meaning only.
    retrieval: Literal["dense", "hybrid"] = "hybrid"
    # The exact-term ranking's weight in the fusion, the meaning ranking's being 1.
    sparse_weight: float = 0.3
    # "local": a cross-encoder (`reranker_model`) rescores the best `rerank_candidates`
    # retrieved chunks and keeps the `ask_top_k` best; "none": they are kept as retrieved.
    reranker: Literal["local", "none"] = "local"
    # bge-reranker-v2-m3 quantized to 8-bit: 0.57 GB rather than 2.27, and faster on a CPU.
    reranker_model: str = "BAAI/bge-reranker-v2-m3-int8"
    rerank_candidates: int = 20
    ask_top_k: int = 8
    ask_min_score: float = 0.4  # bge-m3 cosine similarity below this counts as irrelevant
    # How many of the conversation's last turns a follow-up is rewritten with.
    ask_history_turns: int = 3

    # Tracing (OpenTelemetry), off unless configured. Either an OTLP/HTTP traces endpoint
    # (e.g. http://localhost:4318/v1/traces) with optional headers, `key=value,key=value`;
    # or Langfuse Cloud's free tier: its public and secret keys (and host, if not the EU one).
    tracing_endpoint: str | None = None
    tracing_headers: Annotated[dict[str, str], NoDecode] = {}
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    # How the worker logs: "json", one structured event per line, or "text".
    log_format: Literal["json", "text"] = "json"

    # Replaced settings, read only to say what replaced them.
    transcriber: str | None = None
    generator: str | None = None
    generator_model: str | None = None

    @model_validator(mode="after")
    def _warn_about_replaced_settings(self) -> "Settings":
        replaced = {
            "transcriber": "ECHOLENS_TRANSCRIPTION_CHAIN",
            "generator": "ECHOLENS_GENERATION_CHAIN",
            "generator_model": "ECHOLENS_GROQ_MODEL",
        }
        for old, new in replaced.items():
            if getattr(self, old) is not None:
                warnings.warn(f"ECHOLENS_{old.upper()} is no longer read: use {new}.", stacklevel=2)
        return self

    @field_validator("transcription_chain", "generation_chain", mode="before")
    @classmethod
    def _comma_separated(cls, value: object) -> object:
        """`groq, gemini` in the environment: a list of provider names."""
        if isinstance(value, str):
            return [name.strip() for name in value.split(",") if name.strip()]
        return value

    @field_validator("tracing_headers", mode="before")
    @classmethod
    def _key_value_pairs(cls, value: object) -> object:
        """`Authorization=Bearer x, X-Tenant=a` in the environment: a dict of headers."""
        if isinstance(value, str):
            pairs = (pair.partition("=") for pair in value.split(",") if pair.strip())
            return {key.strip(): val.strip() for key, _, val in pairs}
        return value

    @classmethod
    def from_file(cls, env_file: Path, **overrides: Any) -> "Settings":
        """The settings in `env_file` (rather than the default `.env`), under the environment;
        `overrides` win over both."""
        return cls(_env_file=env_file, **overrides)  # type: ignore[call-arg]

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def kept_audio_dir(self) -> Path:
        """Where audio is kept when `keep_audio` is on, named by Source id."""
        return self.data_dir / "audio"
