"""Contract tests against real YouTube, through yt-dlp.

Opt-in (`uv run pytest -m contract`): they download from YouTube.
"""

from pathlib import Path

import pytest

from echolens.licensing import LicenseRejected
from echolens.sources import VideoMetadata
from echolens.youtube import PlaylistUnavailable, VideoUnavailable, YtDlpResolver

pytestmark = pytest.mark.contract

# "Me at the zoo": the first YouTube video, 19 seconds long.
SHORT_VIDEO_ID = "jNQXAC9IVRw"
# "Google Search Stories", a public playlist from 2010.
PLAYLIST_ID = "PLBCF2DAC6FFB574DE"
AUDIO_EXTENSIONS = {".m4a", ".webm", ".opus", ".ogg", ".mp3"}


def _files_in(directory: Path) -> list[str]:
    return [p.name for p in directory.iterdir()]


async def test_downloads_only_the_audio_and_describes_the_video(tmp_path: Path) -> None:
    audio = await YtDlpResolver().download_audio(SHORT_VIDEO_ID, tmp_path / "source")

    assert audio.path.parent == tmp_path
    assert audio.path.suffix in AUDIO_EXTENSIONS
    assert audio.path.stat().st_size > 0
    assert _files_in(tmp_path) == [audio.path.name]
    metadata = audio.metadata
    assert metadata.video_id == SHORT_VIDEO_ID
    assert metadata.url == f"https://www.youtube.com/watch?v={SHORT_VIDEO_ID}"
    assert metadata.title == "Me at the zoo"
    assert metadata.channel
    assert metadata.published_on is not None and metadata.published_on.year == 2005
    assert metadata.duration_seconds == pytest.approx(19, abs=1)
    assert metadata.license is None  # a standard-license video reports no license


async def test_a_missing_video_is_unavailable_and_leaves_nothing_behind(tmp_path: Path) -> None:
    with pytest.raises(VideoUnavailable):
        await YtDlpResolver().download_audio("aaaaaaaaaaa", tmp_path / "source")

    assert _files_in(tmp_path) == []


async def test_a_video_longer_than_the_limit_is_rejected_before_downloading(
    tmp_path: Path,
) -> None:
    with pytest.raises(VideoUnavailable, match="longer than"):
        await YtDlpResolver(max_duration_seconds=10).download_audio(
            SHORT_VIDEO_ID, tmp_path / "source"
        )

    assert _files_in(tmp_path) == []


async def test_a_check_that_raises_stops_the_download_before_it_starts(
    tmp_path: Path,
) -> None:
    seen: list[VideoMetadata] = []

    def refuse(video: VideoMetadata) -> None:
        seen.append(video)
        raise LicenseRejected(video)

    with pytest.raises(LicenseRejected):
        await YtDlpResolver().download_audio(SHORT_VIDEO_ID, tmp_path / "source", check=refuse)

    assert [video.title for video in seen] == ["Me at the zoo"]
    assert _files_in(tmp_path) == []


async def test_lists_a_playlists_title_and_videos_without_downloading() -> None:
    playlist = await YtDlpResolver().list_playlist(PLAYLIST_ID)

    assert playlist.title == "Google Search Stories"
    assert len(playlist.video_ids) >= 10
    assert all(len(video_id) == 11 for video_id in playlist.video_ids)


async def test_a_missing_playlist_is_unavailable() -> None:
    with pytest.raises(PlaylistUnavailable):
        await YtDlpResolver().list_playlist("PLaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
