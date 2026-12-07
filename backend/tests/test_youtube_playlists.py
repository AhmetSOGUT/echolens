"""Adding a whole YouTube playlist: each video becomes its own Source."""

import httpx
import pytest

from echolens.config import Settings
from echolens.youtube import Playlist, PlaylistUnavailable
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import FakeTranscriber, FakeYouTubeResolver

PLAYLIST_ID = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
PLAYLIST_URL = f"https://www.youtube.com/playlist?list={PLAYLIST_ID}"
VIDEO_IDS = ["dQw4w9WgXcQ", "jNQXAC9IVRw", "9bZkp7q19f0"]


def _resolver() -> FakeYouTubeResolver:
    return FakeYouTubeResolver(
        playlists={PLAYLIST_ID: Playlist(title="Search talks", video_ids=VIDEO_IDS)}
    )


async def test_a_playlist_url_creates_one_source_and_job_per_video(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    resolver = _resolver()
    async with make_client(settings, youtube=resolver) as client:
        response = await client.post("/sources/youtube/playlist", json={"url": PLAYLIST_URL})

        assert response.status_code == 202
        body = response.json()
        assert body["title"] == "Search talks"
        assert body["existing"] == []
        assert [a["source"]["title"] for a in body["added"]] == [
            f"https://www.youtube.com/watch?v={v}" for v in VIDEO_IDS
        ]
        assert all(a["job"]["status"] == "queued" for a in body["added"])
        assert len({a["job"]["id"] for a in body["added"]}) == 3

        await run_worker(FakeTranscriber(), youtube=resolver)

        sources = (await client.get("/sources")).json()
    assert len(sources) == 3
    assert {s["status"] for s in sources} == {"ready"}
    assert sorted(resolver.calls) == sorted(VIDEO_IDS)


async def test_videos_already_in_the_archive_are_not_added_again(
    settings: Settings, make_client: ClientFactory
) -> None:
    async with make_client(settings, youtube=_resolver()) as client:
        already = await client.post(
            "/sources/youtube", json={"url": "https://youtu.be/jNQXAC9IVRw"}
        )

        body = (await client.post("/sources/youtube/playlist", json={"url": PLAYLIST_URL})).json()
        again = (await client.post("/sources/youtube/playlist", json={"url": PLAYLIST_URL})).json()
        sources = (await client.get("/sources")).json()

    assert [e["source"]["id"] for e in body["existing"]] == [already.json()["source"]["id"]]
    assert len(body["added"]) == 2
    assert again["added"] == []
    assert len(again["existing"]) == 3
    assert len(sources) == 3


async def test_a_playlist_listing_a_video_twice_adds_it_once(
    settings: Settings, make_client: ClientFactory
) -> None:
    resolver = FakeYouTubeResolver(
        playlists={PLAYLIST_ID: Playlist(title="Repeats", video_ids=["dQw4w9WgXcQ"] * 2)}
    )
    async with make_client(settings, youtube=resolver) as client:
        body = (await client.post("/sources/youtube/playlist", json={"url": PLAYLIST_URL})).json()

    assert len(body["added"]) == 1
    assert len(body["existing"]) == 1


@pytest.mark.parametrize(
    "url",
    [
        f"youtube.com/playlist?list={PLAYLIST_ID}",
        f"https://m.youtube.com/playlist?list={PLAYLIST_ID}&si=abc",
    ],
)
async def test_common_playlist_url_forms_resolve_to_the_playlist(
    settings: Settings, make_client: ClientFactory, url: str
) -> None:
    async with make_client(settings, youtube=_resolver()) as client:
        response = await client.post("/sources/youtube/playlist", json={"url": url})

    assert response.status_code == 202
    assert len(response.json()["added"]) == 3


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/playlist",
        "https://vimeo.com/showcase/123",
        "not a url",
    ],
)
async def test_urls_that_are_not_youtube_playlists_are_rejected(
    client: httpx.AsyncClient, url: str
) -> None:
    response = await client.post("/sources/youtube/playlist", json={"url": url})

    assert response.status_code == 422
    assert response.json()["detail"] == "That is not a YouTube playlist URL."
    assert (await client.get("/sources")).json() == []


async def test_a_playlist_that_cannot_be_read_is_rejected_with_a_readable_error(
    settings: Settings, make_client: ClientFactory
) -> None:
    resolver = FakeYouTubeResolver(error=PlaylistUnavailable("This playlist could not be read."))
    async with make_client(settings, youtube=resolver) as client:
        response = await client.post("/sources/youtube/playlist", json={"url": PLAYLIST_URL})
        sources = (await client.get("/sources")).json()

    assert response.status_code == 422
    assert response.json()["detail"] == "This playlist could not be read."
    assert sources == []
