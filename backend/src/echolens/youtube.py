"""The YouTube Source adapter: a video URL in, its audio on disk plus its metadata out.

EchoLens downloads only the audio, and deletes it once transcribed; playback uses the
embedded YouTube player, so video is never hosted.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

import anyio
import anyio.to_thread

from echolens.ingestion import VideoMetadata
from echolens.uploads import FetchedMedia, SourceRejected

log = logging.getLogger(__name__)

STANDARD_LICENSE = "Standard YouTube License"

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"})
_ID_PATH_PREFIXES = ("shorts", "embed", "live", "v")


class NotAYouTubeVideo(SourceRejected):
    def __init__(self) -> None:
        super().__init__("That is not a YouTube video URL.")


class VideoUnavailable(SourceRejected):
    """The video exists as a URL but its audio can't be fetched (private, removed, live...)."""


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def parse_video_id(url: str) -> str | None:
    """The video id in a YouTube video URL (watch, youtu.be, shorts, embed or live), else None."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    segments = [s for s in parts.path.split("/") if s]
    candidate: str | None = None
    if parts.scheme not in {"http", "https"}:
        return None
    if host == "youtu.be" and segments:
        candidate = segments[0]
    elif host in _YOUTUBE_HOSTS:
        if segments == ["watch"]:
            candidate = parse_qs(parts.query).get("v", [None])[0]
        elif len(segments) >= 2 and segments[0] in _ID_PATH_PREFIXES:
            candidate = segments[1]
    return candidate if candidate and _VIDEO_ID.fullmatch(candidate) else None


@dataclass(frozen=True)
class DownloadedAudio:
    path: Path
    metadata: VideoMetadata


class YouTubeResolver(Protocol):
    """Fetches a YouTube video's audio and metadata."""

    async def download_audio(self, video_id: str, destination: Path) -> DownloadedAudio:
        """Download only the audio to `destination` plus the extension the resolver picks.

        Raises VideoUnavailable when the video can't be fetched; leaves no file behind then.
        """
        ...


class YouTubeAdapter:
    """The Source adapter for a single YouTube video URL."""

    def __init__(self, url: str, resolver: YouTubeResolver) -> None:
        self._url = url
        self._resolver = resolver

    async def fetch(self, source_id: uuid.UUID, media_dir: Path) -> FetchedMedia:
        video_id = parse_video_id(self._url)
        if video_id is None:
            raise NotAYouTubeVideo()
        await anyio.Path(media_dir).mkdir(parents=True, exist_ok=True)
        audio = await self._resolver.download_audio(video_id, media_dir / str(source_id))
        return FetchedMedia(
            kind="youtube", title=audio.metadata.title, path=audio.path, video=audio.metadata
        )


class YtDlpResolver:
    """Downloads with yt-dlp: the best audio-only stream, never the video."""

    async def download_audio(self, video_id: str, destination: Path) -> DownloadedAudio:
        return await anyio.to_thread.run_sync(self._download, video_id, destination)

    def _download(self, video_id: str, destination: Path) -> DownloadedAudio:
        import yt_dlp

        options: dict[str, Any] = {
            "format": "bestaudio",
            "outtmpl": f"{destination}.%(ext)s",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(watch_url(video_id), download=False)
                if info.get("is_live"):
                    raise VideoUnavailable("Live streams can't be added; try again once it ends.")
                info = ydl.process_ie_result(info, download=True)
        except yt_dlp.utils.DownloadError as exc:
            _remove_partial_downloads(destination)
            log.warning("yt-dlp could not download %s: %s", video_id, exc)
            raise VideoUnavailable(
                "This YouTube video could not be downloaded. It may be private, removed "
                "or region-locked."
            ) from exc
        except BaseException:
            _remove_partial_downloads(destination)
            raise
        return DownloadedAudio(
            path=Path(info["requested_downloads"][0]["filepath"]), metadata=_metadata(info)
        )


def _metadata(info: dict[str, Any]) -> VideoMetadata:
    upload_date = info.get("upload_date")
    return VideoMetadata(
        video_id=info["id"],
        url=watch_url(info["id"]),
        title=info.get("title") or info["id"],
        channel=info.get("channel") or info.get("uploader") or "",
        description=info.get("description") or "",
        published_on=datetime.strptime(upload_date, "%Y%m%d").date() if upload_date else None,
        duration_seconds=float(info["duration"]) if info.get("duration") else None,
        license=info.get("license") or STANDARD_LICENSE,
    )


def _remove_partial_downloads(destination: Path) -> None:
    for leftover in destination.parent.glob(f"{destination.name}.*"):
        leftover.unlink(missing_ok=True)
