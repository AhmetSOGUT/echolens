"""YouTube Sources: recognising a video or playlist URL, listing a playlist's videos, and
downloading a video's audio plus metadata.

The API records a YouTube Source from its URL alone (a playlist becomes one Source per
video); the ingestion worker downloads the audio. EchoLens downloads only the audio, and
deletes it once transcribed; playback uses the embedded YouTube player, so video is never
hosted.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

import anyio.to_thread

from echolens.sources import SourceRejected, VideoMetadata
from echolens.transcription import format_timestamp

log = logging.getLogger(__name__)

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{10,64}")
# How a flat playlist listing names videos that can't be watched any more.
_UNAVAILABLE_TITLES = frozenset({"[Private video]", "[Deleted video]"})
_YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"})
_ID_PATH_PREFIXES = ("shorts", "embed", "live", "v")


class NotAYouTubeVideo(SourceRejected):
    def __init__(self) -> None:
        super().__init__("That is not a YouTube video URL.")


class NotAYouTubePlaylist(SourceRejected):
    def __init__(self) -> None:
        super().__init__("That is not a YouTube playlist URL.")


class PlaylistUnavailable(SourceRejected):
    """The playlist can't be listed (private, removed, empty...). The message says why."""


@dataclass(frozen=True)
class Playlist:
    title: str
    video_ids: list[str]  # in playlist order; may repeat a video


# Called with a video's metadata before its audio is downloaded; raises to stop the download.
VideoCheck = Callable[[VideoMetadata], None]


class VideoUnavailable(Exception):
    """The video's audio can't be downloaded (private, removed, live, too long...). The
    message is worth showing to the user."""


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def playlist_url(playlist_id: str) -> str:
    return f"https://www.youtube.com/playlist?list={playlist_id}"


def _url_parts(url: str) -> tuple[str, list[str], dict[str, list[str]]] | None:
    """A URL's lower-cased host, path segments and query; None unless it is http(s)."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        return None
    segments = [s for s in parts.path.split("/") if s]
    return (parts.hostname or "").lower(), segments, parse_qs(parts.query)


def parse_playlist_id(url: str) -> str | None:
    """The playlist id in a YouTube playlist page URL (`/playlist?list=...`), else None.

    A watch URL that also names a playlist (`watch?v=...&list=...`) is a video, not this.
    """
    url_parts = _url_parts(url)
    if url_parts is None:
        return None
    host, segments, query = url_parts
    if host not in _YOUTUBE_HOSTS or segments != ["playlist"]:
        return None
    candidate = query.get("list", [None])[0]
    return candidate if candidate and _PLAYLIST_ID.fullmatch(candidate) else None


def parse_video_id(url: str) -> str | None:
    """The video id in a YouTube video URL (watch, youtu.be, shorts, embed or live), else None."""
    url_parts = _url_parts(url)
    if url_parts is None:
        return None
    host, segments, query = url_parts
    candidate: str | None = None
    if host == "youtu.be" and segments:
        candidate = segments[0]
    elif host in _YOUTUBE_HOSTS:
        if segments == ["watch"]:
            candidate = query.get("v", [None])[0]
        elif len(segments) >= 2 and segments[0] in _ID_PATH_PREFIXES:
            candidate = segments[1]
    return candidate if candidate and _VIDEO_ID.fullmatch(candidate) else None


@dataclass(frozen=True)
class DownloadedAudio:
    path: Path
    metadata: VideoMetadata


class YouTubeResolver(Protocol):
    """Fetches a YouTube video's audio and metadata, and lists playlists."""

    async def list_playlist(self, playlist_id: str) -> Playlist:
        """The playlist's title and the ids of the videos in it that can still be watched.

        Raises PlaylistUnavailable when it can't be listed or has no such videos.
        """
        ...

    async def download_audio(
        self, video_id: str, destination: Path, *, check: VideoCheck | None = None
    ) -> DownloadedAudio:
        """Download only the audio to `destination` plus the extension the resolver picks.

        `check`, if given, sees the video's metadata first; whatever it raises propagates,
        and nothing is downloaded. Raises VideoUnavailable when the video can't be fetched.
        Leaves no file behind when it raises.
        """
        ...


class YtDlpResolver:
    """Downloads with yt-dlp: the best audio-only stream, never the video.

    Videos longer than `max_duration_seconds` are rejected before anything is downloaded.
    """

    def __init__(self, *, max_duration_seconds: float | None = None) -> None:
        self._max_duration_seconds = max_duration_seconds

    async def list_playlist(self, playlist_id: str) -> Playlist:
        return await anyio.to_thread.run_sync(self._list_playlist, playlist_id)

    def _list_playlist(self, playlist_id: str) -> Playlist:
        import yt_dlp

        options: dict[str, Any] = {
            # Only the listing: no request per video.
            "extract_flat": "in_playlist",
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(playlist_url(playlist_id), download=False)
        except yt_dlp.utils.YoutubeDLError as exc:
            log.warning("yt-dlp could not list playlist %s: %s", playlist_id, exc)
            raise PlaylistUnavailable(
                "This playlist could not be read. It may be private or removed."
            ) from exc
        video_ids = [
            entry["id"]
            for entry in info.get("entries") or []
            if entry
            and _VIDEO_ID.fullmatch(str(entry.get("id") or ""))
            and entry.get("title") not in _UNAVAILABLE_TITLES
        ]
        if not video_ids:
            raise PlaylistUnavailable("This playlist has no videos that can be added.")
        return Playlist(title=info.get("title") or playlist_id, video_ids=video_ids)

    async def download_audio(
        self, video_id: str, destination: Path, *, check: VideoCheck | None = None
    ) -> DownloadedAudio:
        return await anyio.to_thread.run_sync(self._download, video_id, destination, check)

    def _download(
        self, video_id: str, destination: Path, check: VideoCheck | None
    ) -> DownloadedAudio:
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
                self._check_downloadable(info)
                if check is not None:
                    check(_metadata(info))
                info = ydl.process_ie_result(info, download=True)
                path = Path(info["requested_downloads"][0]["filepath"])
        except (yt_dlp.utils.YoutubeDLError, KeyError, IndexError) as exc:
            _remove_partial_downloads(destination)
            log.warning("yt-dlp could not download %s: %s", video_id, exc)
            raise VideoUnavailable(
                "This YouTube video could not be downloaded. It may be private, removed "
                "or region-locked."
            ) from exc
        except BaseException:
            _remove_partial_downloads(destination)
            raise
        return DownloadedAudio(path=path, metadata=_metadata(info))

    def _check_downloadable(self, info: dict[str, Any]) -> None:
        if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming"}:
            raise VideoUnavailable("Live streams and premieres can't be added until they end.")
        duration = info.get("duration")
        limit = self._max_duration_seconds
        if limit is not None and duration and duration > limit:
            raise VideoUnavailable(
                f"This video is longer than the {format_timestamp(limit)} limit "
                "(ECHOLENS_MAX_VIDEO_SECONDS)."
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
        # yt-dlp reports a license only when YouTube shows one (e.g. Creative Commons).
        license=info.get("license") or None,
    )


def _remove_partial_downloads(destination: Path) -> None:
    for leftover in destination.parent.glob(f"{destination.name}.*"):
        leftover.unlink(missing_ok=True)
