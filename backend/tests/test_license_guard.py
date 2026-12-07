"""The license guard: each YouTube video's license is checked before its audio is downloaded.

`warn` (the default) ingests non-Creative-Commons videos with a visible warning; `cc-only`
(the public demo) refuses them.
"""

import httpx

from echolens.config import Settings
from echolens.youtube import Playlist, playlist_url
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import FakeTranscriber, FakeYouTubeResolver

VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
CC_BY = "Creative Commons Attribution license (reuse allowed)"
STANDARD = None  # YouTube reports no license for its standard one
PLAYLIST_ID = "PLmixedLicenses"
CC_VIDEO = "ccVideo0001"
STANDARD_VIDEO = "stdVideo001"


async def _add(client: httpx.AsyncClient, url: str = VIDEO_URL) -> str:
    response = await client.post("/sources/youtube", json={"url": url})
    assert response.status_code == 202
    source_id: str = response.json()["source"]["id"]
    return source_id


async def test_warn_policy_ingests_a_non_cc_video_with_a_visible_warning(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = await _add(client)

    await run_worker(FakeTranscriber(), youtube=FakeYouTubeResolver(license=None))

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["video"]["license"] is None
    assert "not licensed under Creative Commons" in source["video"]["license_warning"]


async def test_cc_only_policy_refuses_a_non_cc_video_before_downloading_it(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    source_id = await _add(client)
    resolver = FakeYouTubeResolver(license=STANDARD)
    transcriber = FakeTranscriber()

    await run_worker(
        transcriber,
        youtube=resolver,
        settings=settings.model_copy(update={"license_policy": "cc-only"}),
    )

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "failed"
    assert source["error"] == (
        "This video is under the standard YouTube license, and this EchoLens only ingests "
        "Creative Commons videos (ECHOLENS_LICENSE_POLICY=cc-only)."
    )
    # The Source still shows which video was refused, and why.
    assert source["title"] == "Search engines, explained"
    assert source["video"]["license"] is None
    assert source["video"]["license_warning"] is not None
    assert resolver.downloaded == []
    assert transcriber.calls == []


async def test_cc_only_policy_ingests_a_creative_commons_video_without_a_warning(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    source_id = await _add(client)

    await run_worker(
        FakeTranscriber(),
        youtube=FakeYouTubeResolver(license=CC_BY),
        settings=settings.model_copy(update={"license_policy": "cc-only"}),
    )

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["video"]["license"] == CC_BY
    assert source["video"]["license_warning"] is None


async def test_the_license_is_checked_per_video_not_per_channel(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    # One channel's playlist, whose videos carry different licenses.
    resolver = FakeYouTubeResolver(
        playlists={PLAYLIST_ID: Playlist(title="Talks", video_ids=[CC_VIDEO, STANDARD_VIDEO])},
        titles={CC_VIDEO: "Open talk", STANDARD_VIDEO: "Closed talk"},
        licenses={CC_VIDEO: CC_BY, STANDARD_VIDEO: STANDARD},
    )
    async with make_client(settings, youtube=resolver) as client:
        response = await client.post(
            "/sources/youtube/playlist", json={"url": playlist_url(PLAYLIST_ID)}
        )
        assert response.status_code == 202

        await run_worker(
            FakeTranscriber(),
            youtube=resolver,
            settings=settings.model_copy(update={"license_policy": "cc-only"}),
        )

        sources = {s["title"]: s for s in (await client.get("/sources")).json()}
    assert sources["Open talk"]["status"] == "ready"
    assert sources["Closed talk"]["status"] == "failed"
    assert resolver.downloaded == [CC_VIDEO]
