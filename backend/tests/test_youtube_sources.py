import httpx
import pytest

from echolens.config import Settings
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeTranscriber, FakeYouTubeResolver

VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


async def test_adding_a_youtube_url_creates_a_queued_source_with_the_video_metadata(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/sources/youtube", json={"url": VIDEO_URL})

    assert response.status_code == 202
    body = response.json()
    source = body["source"]
    assert source["kind"] == "youtube"
    assert source["title"] == "Search engines, explained"
    assert source["status"] == "queued"
    assert source["video"] == {
        "video_id": "dQw4w9WgXcQ",
        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "channel": "The Search Show",
        "description": "A conversation about how search works.",
        "published_on": "2024-03-15",
        "duration_seconds": 180.0,
        "license": "Creative Commons Attribution license (reuse allowed)",
    }
    assert (await client.get(f"/sources/{source['id']}")).json() == source
    assert body["job"]["status"] == "queued"


async def test_only_the_audio_is_kept_until_it_is_transcribed(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    started = (await client.post("/sources/youtube", json={"url": VIDEO_URL})).json()
    assert [p.suffix for p in settings.uploads_dir.iterdir()] == [".webm"]

    await run_worker(FakeTranscriber())

    source = (await client.get(f"/sources/{started['source']['id']}")).json()
    assert source["status"] == "ready"
    assert source["language"] == "en"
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
    settings: Settings, make_client: ClientFactory, url: str
) -> None:
    resolver = FakeYouTubeResolver()
    async with make_client(settings, youtube=resolver) as client:
        response = await client.post("/sources/youtube", json={"url": url})

    assert response.status_code == 202
    assert resolver.calls == ["dQw4w9WgXcQ"]
    assert response.json()["source"]["video"]["url"] == VIDEO_URL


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
    settings: Settings, make_client: ClientFactory, url: str
) -> None:
    resolver = FakeYouTubeResolver()
    async with make_client(settings, youtube=resolver) as client:
        response = await client.post("/sources/youtube", json={"url": url})

        assert response.status_code == 422
        assert response.json()["detail"] == "That is not a YouTube video URL."
        assert (await client.get("/sources")).json() == []
    assert resolver.calls == []


async def test_videos_that_cannot_be_downloaded_are_rejected_with_a_readable_error(
    settings: Settings, make_client: ClientFactory
) -> None:
    resolver = FakeYouTubeResolver(unavailable="This YouTube video could not be downloaded.")
    async with make_client(settings, youtube=resolver) as client:
        response = await client.post("/sources/youtube", json={"url": VIDEO_URL})

        assert response.status_code == 422
        assert response.json()["detail"] == "This YouTube video could not be downloaded."
        assert (await client.get("/sources")).json() == []
    assert not settings.uploads_dir.exists() or not any(settings.uploads_dir.iterdir())


async def test_citations_from_a_youtube_source_carry_its_channel_and_video(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = (await client.post("/sources/youtube", json={"url": VIDEO_URL})).json()
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))

    body = (
        await client.post("/ask", json={"question": "Where does Qdrant keep embeddings?"})
    ).json()

    [citation] = body["citations"]
    assert citation["source_id"] == started["source"]["id"]
    assert citation["source_title"] == "Search engines, explained"
    assert citation["source_kind"] == "youtube"
    assert citation["channel"] == "The Search Show"
    assert citation["video_id"] == "dQw4w9WgXcQ"
    assert citation["start_seconds"] == 120.0
