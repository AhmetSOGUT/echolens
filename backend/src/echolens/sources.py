"""What every Source shares, whichever adapter added it."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

SourceKind = Literal["upload", "youtube"]


@dataclass(frozen=True)
class VideoMetadata:
    """What a video platform says about a video Source."""

    video_id: str
    url: str
    title: str
    channel: str
    description: str
    published_on: date | None
    duration_seconds: float | None
    license: str | None  # as the platform reports it; None when it reports none


class SourceRejected(Exception):
    """What the user added can't become a Source. Subclasses say why."""
