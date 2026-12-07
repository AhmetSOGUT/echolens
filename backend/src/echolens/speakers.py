"""The speaker extraction capability: who appears in a recording, read from its metadata.

EchoLens has no speaker diarization, so a transcript doesn't say who is talking. A video's
title and description usually name its host and guests; an LLM extracts them, and answers
use them as Source context ("who said that?").
"""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Speakers:
    """Who appears in a recording, by role. Either list may be empty."""

    hosts: list[str] = field(default_factory=list)
    guests: list[str] = field(default_factory=list)


class SpeakerExtractionError(Exception):
    """The names couldn't be extracted. Ingestion goes on without them."""


class SpeakerExtractor(Protocol):
    """Names the host(s) and guest(s) a recording's title and description mention."""

    async def extract(self, title: str, description: str) -> Speakers:
        """Raises SpeakerExtractionError when it can't tell."""
        ...
