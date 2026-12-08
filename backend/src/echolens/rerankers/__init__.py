"""Reranking providers behind the `Reranker` interface."""

from echolens.config import Settings
from echolens.reranking import Reranker


def build_reranker(settings: Settings) -> Reranker | None:
    """The reranker selected by `ECHOLENS_RERANKER`; None when reranking is off."""
    if settings.reranker == "none":
        return None

    from echolens.rerankers.fastembed import FastEmbedReranker

    return FastEmbedReranker(model=settings.reranker_model, cache_dir=settings.model_cache_dir)
