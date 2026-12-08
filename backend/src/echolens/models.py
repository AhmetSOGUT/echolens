"""The local models a configuration needs, and downloading them ahead of first use, so the
first ingestion or question doesn't wait for gigabytes to arrive."""

from dataclasses import dataclass
from typing import Literal, Protocol

import httpx

from echolens.config import Settings

ModelKind = Literal["whisper", "embedding", "reranker", "ollama"]


@dataclass(frozen=True)
class ModelDownload:
    kind: ModelKind
    name: str

    def __str__(self) -> str:
        what = {
            "whisper": "Whisper",
            "embedding": "embedding model",
            "reranker": "reranking model",
            "ollama": "Ollama model",
        }
        return f"{what[self.kind]} {self.name}"


class ModelDownloadError(Exception):
    """A model could not be downloaded; the message says why and what to do."""


class ModelDownloader(Protocol):
    def download(self, model: ModelDownload) -> None: ...


def required_models(settings: Settings) -> list[ModelDownload]:
    """The local models the configured providers use; API providers need none."""
    models = []
    if "faster-whisper" in settings.transcription_chain:
        models.append(ModelDownload("whisper", settings.faster_whisper_model))
    if settings.embedder == "local":
        models.append(ModelDownload("embedding", settings.embedding_model))
    if settings.reranker == "local":
        models.append(ModelDownload("reranker", settings.reranker_model))
    if "ollama" in settings.generation_chain:
        models.append(ModelDownload("ollama", settings.ollama_model))
    return models


_NEEDS_LOCAL_EXTRA = (
    "{package} is not installed here. Install the `local` extra (`uv sync --extra local`), "
    "or download inside Docker: `docker compose run --rm worker echolens download-models`."
)


class LocalModelDownloader:
    """Downloads into the caches the providers load from: Hugging Face's (Whisper), fastembed's
    (`model_cache_dir`) and Ollama's."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def download(self, model: ModelDownload) -> None:
        if model.kind == "whisper":
            self._whisper(model.name)
        elif model.kind == "embedding":
            self._embedding(model.name)
        elif model.kind == "reranker":
            self._reranker(model.name)
        else:
            self._ollama(model.name)

    def _whisper(self, name: str) -> None:
        try:
            from faster_whisper import download_model
        except ImportError as exc:
            raise ModelDownloadError(_NEEDS_LOCAL_EXTRA.format(package="faster-whisper")) from exc
        try:
            download_model(name)
        except Exception as exc:  # Hugging Face's errors vary: network, unknown model, disk
            raise ModelDownloadError(f"Whisper {name} could not be downloaded: {exc}") from exc

    def _embedding(self, name: str) -> None:
        try:
            import fastembed  # noqa: F401
        except ImportError as exc:
            raise ModelDownloadError(_NEEDS_LOCAL_EXTRA.format(package="fastembed")) from exc
        from echolens.embedders.fastembed import FastEmbedEmbedder

        try:
            FastEmbedEmbedder(model=name, cache_dir=self._settings.model_cache_dir).load()
        except Exception as exc:
            raise ModelDownloadError(f"{name} could not be downloaded: {exc}") from exc

    def _reranker(self, name: str) -> None:
        try:
            import fastembed  # noqa: F401
        except ImportError as exc:
            raise ModelDownloadError(_NEEDS_LOCAL_EXTRA.format(package="fastembed")) from exc
        from echolens.rerankers.fastembed import FastEmbedReranker

        try:
            FastEmbedReranker(model=name, cache_dir=self._settings.model_cache_dir).load()
        except Exception as exc:
            raise ModelDownloadError(f"{name} could not be downloaded: {exc}") from exc

    def _ollama(self, name: str) -> None:
        url = f"{self._settings.ollama_url.rstrip('/')}/api/pull"
        try:
            response = httpx.post(url, json={"model": name, "stream": False}, timeout=None)
        except httpx.HTTPError as exc:
            raise ModelDownloadError(
                f"Ollama isn't running at {self._settings.ollama_url}. Install it from "
                f"https://ollama.com, start it, then run `ollama pull {name}`."
            ) from exc
        if response.status_code >= 400:
            raise ModelDownloadError(
                f"Ollama could not pull {name} (HTTP {response.status_code}): {response.text}"
            )
