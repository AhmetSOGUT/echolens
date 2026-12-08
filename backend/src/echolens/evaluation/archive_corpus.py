"""An evaluation corpus from the archive: its ready Sources' transcripts, so golden questions
can be drafted, and retrieval evaluated, over what a deployment (the demo) actually holds."""

import re

import asyncpg

from echolens.evaluation.golden import Corpus, CorpusSource
from echolens.ingestion import Source, get_segments, get_source, ready_source_ids


async def corpus_from_archive(pool: asyncpg.Pool) -> Corpus:
    """The archive's ready Sources, oldest first. A YouTube Source's key is its video id; an
    upload's is its title as a slug, with the start of its id to keep keys unique."""
    sources: list[Source] = []
    for source_id in await ready_source_ids(pool):
        source = await get_source(pool, source_id)
        if source is not None:
            sources.append(source)
    return Corpus(
        sources=[
            CorpusSource(
                key=source.video.video_id
                if source.video is not None
                else f"{_slug(source.title)}-{str(source.id)[:8]}",
                title=source.title,
                language=source.language or "und",
                segments=await get_segments(pool, source.id),
                hosts=list(source.speakers.hosts),
                guests=list(source.speakers.guests),
            )
            for source in sources
        ]
    )


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "source"
