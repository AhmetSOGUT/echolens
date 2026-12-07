import asyncio
from pathlib import Path

import httpx
import pytest

from echolens.config import Settings
from echolens.transcription import Transcript
from echolens.youtube import DownloadedAudio, VideoCheck, VideoUnavailable
from tests.conftest import WorkerRunner
from tests.fakes import SEARCH_TALK, FakeTranscriber, FakeYouTubeResolver

VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


async def _add(client: httpx.AsyncClient, url: str = VIDEO_URL) -> dict[str, str]:
    response = await client.post("/sources/youtube", json={"url": url})
    assert response.status_code == 202
    source: dict[str, str] = response.json()["source"]
    return source


async def test_adding_a_youtube_url_queues_it_without_waiting_for_the_download(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    response = await client.post("/sources/youtube", json={"url": VIDEO_URL})

    assert response.status_code == 202
    body = response.json()
    source = body["source"]
    assert source["kind"] == "youtube"
    assert source["title"] == VIDEO_URL  # until the download reports the video's title
    assert source["status"] == "queued"
    assert source["video"] is None
    assert body["job"]["status"] == "queued"
    assert not settings.uploads_dir.exists() or not any(settings.uploads_dir.iterdir())


async def test_the_worker_downloads_the_audio_and_stores_the_video_metadata(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = (await _add(client))["id"]

    await run_worker(FakeTranscriber())

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["title"] == "Search engines, explained"
    assert source["language"] == "en"
    assert source["video"] == {
        "video_id": "dQw4w9WgXcQ",
        "url": VIDEO_URL,
        "channel": "The Search Show",
        "description": "A conversation about how search works.",
        "published_on": "2024-03-15",
        "duration_seconds": 180.0,
        "license": "Creative Commons Attribution license (reuse allowed)",
        "license_warning": None,
    }


async def test_job_reports_downloading_while_the_audio_downloads(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = (await _add(client))["id"]
    observed: list[str] = []

    class ObservingResolver(FakeYouTubeResolver):
        async def download_audio(
            self, video_id: str, destination: Path, *, check: VideoCheck | None = None
        ) -> DownloadedAudio:
            observed.append((await client.get(f"/sources/{source_id}")).json()["status"])
            return await super().download_audio(video_id, destination, check=check)

    await run_worker(FakeTranscriber(), youtube=ObservingResolver())

    assert observed == ["downloading"]


async def test_only_the_audio_is_kept_until_it_is_transcribed(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    stored: list[str] = []

    class ObservingTranscriber(FakeTranscriber):
        async def transcribe(self, media_path: Path) -> Transcript:
            stored.extend(p.suffix for p in settings.uploads_dir.iterdir())
            return await super().transcribe(media_path)

    await _add(client)
    await run_worker(ObservingTranscriber())

    assert stored == [".webm"]
    assert not any(settings.uploads_dir.iterdir())


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
        "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1234567890",
        "youtube.com/watch?v=dQw4w9WgXcQ",
    ],
)
async def test_common_youtube_url_forms_resolve_to_the_video(
    client: httpx.AsyncClient, run_worker: WorkerRunner, url: str
) -> None:
    resolver = FakeYouTubeResolver()

    source = await _add(client, url)
    await run_worker(FakeTranscriber(), youtube=resolver)

    assert source["title"] == VIDEO_URL
    assert resolver.calls == ["dQw4w9WgXcQ"]


@pytest.mark.parametrize(
    "url",
    [
        "https://vimeo.com/123456789",
        "https://www.youtube.com/channel/UC1234567890",
        "https://www.youtube.com/watch?v=too-short",
        "https://www.youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
        "not a url",
    ],
)
async def test_urls_that_are_not_youtube_videos_are_rejected(
    client: httpx.AsyncClient, url: str
) -> None:
    response = await client.post("/sources/youtube", json={"url": url})

    assert response.status_code == 422
    assert response.json()["detail"] == "That is not a YouTube video URL."
    assert (await client.get("/sources")).json() == []


async def test_a_video_that_cannot_be_downloaded_ends_as_failed_with_a_readable_error(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    source_id = (await _add(client))["id"]
    unavailable = FakeYouTubeResolver(
        error=VideoUnavailable("This YouTube video could not be downloaded.")
    )

    await run_worker(FakeTranscriber(), youtube=unavailable)

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "failed"
    assert source["error"] == "This YouTube video could not be downloaded."
    assert source["video"] is None
    assert not any(settings.uploads_dir.iterdir())


async def test_an_interrupted_download_ends_as_failed(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = (await _add(client))["id"]

    await run_worker(FakeTranscriber(), youtube=FakeYouTubeResolver(error=asyncio.CancelledError()))

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "failed"
    assert source["error"] == "Download was interrupted."


async def test_citations_from_a_youtube_source_carry_its_channel_and_video(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = (await _add(client))["id"]
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))

    body = (
        await client.post("/ask", json={"question": "Where does Qdrant keep embeddings?"})
    ).json()

    [citation] = body["citations"]
    assert citation["source_id"] == source_id
    assert citation["source_title"] == "Search engines, explained"
    assert citation["source_kind"] == "youtube"
    assert citation["channel"] == "The Search Show"
    assert citation["video_id"] == "dQw4w9WgXcQ"
    assert citation["start_seconds"] == 120.0


async def test_re_adding_a_video_returns_the_existing_source_instead_of_a_duplicate(
    client: httpx.AsyncClient,
) -> None:
    first = await client.post("/sources/youtube", json={"url": VIDEO_URL})

    again = await client.post("/sources/youtube", json={"url": "https://youtu.be/dQw4w9WgXcQ"})

    assert first.status_code == 202
    assert again.status_code == 200
    assert again.json()["source"]["id"] == first.json()["source"]["id"]
    assert again.json()["job"]["id"] == first.json()["job"]["id"]
    assert [s["id"] for s in (await client.get("/sources")).json()] == [
        first.json()["source"]["id"]
    ]


async def test_a_video_is_recognised_as_a_duplicate_after_it_has_been_ingested(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = (await _add(client))["id"]
    await run_worker(FakeTranscriber())

    again = await client.post("/sources/youtube", json={"url": VIDEO_URL})

    assert again.status_code == 200
    assert again.json()["source"]["id"] == source_id
    assert again.json()["source"]["status"] == "ready"
