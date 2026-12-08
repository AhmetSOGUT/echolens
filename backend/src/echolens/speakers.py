"""The speaker extraction capability: who appears in a recording, read from its metadata.

EchoLens has no speaker diarization, so a transcript doesn't say who is talking. A video's
title and description usually name its host and guests; an LLM extracts them, and answers
use them as Source context ("who said that?").
"""

from dataclasses import dataclass, field
from typing import Protocol

from echolens.providers import ProviderUnavailable, ServedBy


@dataclass(frozen=True)
class Speakers:
    """Who appears in a recording, by role. Either list may be empty."""

    hosts: list[str] = field(default_factory=list)
    guests: list[str] = field(default_factory=list)


class SpeakerExtractionError(Exception):
    """The names couldn't be extracted. Ingestion goes on without them."""


class SpeakerExtractionUnavailable(SpeakerExtractionError, ProviderUnavailable):
    """The provider's rate limit or quota was hit, or it isn't set up; the next provider in
    the chain is tried."""


class SpeakerExtractor(Protocol):
    """Names the host(s) and guest(s) a recording's title and description mention."""

    @property
    def served_by(self) -> ServedBy: ...

    async def extract(self, title: str, description: str) -> Speakers:
        """Raises SpeakerExtractionError when it can't tell."""
        ...
