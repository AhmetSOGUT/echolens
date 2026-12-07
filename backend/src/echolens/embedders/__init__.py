"""Embedding providers behind the `Embedder` interface."""

from echolens.config import Settings
from echolens.embedding import Embedder


def build_embedder(settings: Settings) -> Embedder:
    from echolens.embedders.fastembed import FastEmbedEmbedder

    return FastEmbedEmbedder(model=settings.embedding_model, cache_dir=settings.model_cache_dir)
