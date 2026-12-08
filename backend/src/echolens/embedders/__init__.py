"""Embedding providers behind the `Embedder` interface.

Embeddings have no fallback chain: each model has its own vector space, so an index built
with one can't be searched with another (see docs/adr/0003-provider-chains.md)."""

from echolens.config import Settings
from echolens.embedding import Embedder


def build_embedder(settings: Settings) -> Embedder:
    """The embedder selected by `ECHOLENS_EMBEDDER`."""
    if settings.embedder == "gemini":
        from echolens.embedders.gemini import GeminiEmbedder

        return GeminiEmbedder(
            api_key=settings.gemini_api_key, model=settings.gemini_embedding_model
        )

    from echolens.embedders.fastembed import FastEmbedEmbedder

    return FastEmbedEmbedder(model=settings.embedding_model, cache_dir=settings.model_cache_dir)


def embedding_model_setting(settings: Settings) -> str:
    """The name of the setting that holds the configured embedder's model."""
    return "gemini_embedding_model" if settings.embedder == "gemini" else "embedding_model"


def embedding_model_name(settings: Settings) -> str:
    """The configured embedding model: what an index's vectors are tied to."""
    model: str = getattr(settings, embedding_model_setting(settings))
    return model
