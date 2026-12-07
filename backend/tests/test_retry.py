"""Retrying a Source whose ingestion failed."""

import uuid

import httpx

from echolens.config import Settings
from echolens.transcription import TranscriptionRateLimited
from echolens.youtube import VideoUnavailable
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import FakeTranscriber, FakeYouTubeResolver

RATE_LIMITED = TranscriptionRateLimited("Groq's rate limit was reached. Try again later.")


async def _upload(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/sources", files={"file": ("talk.mp3", b"ID3-fake-audio", "audio/mpeg")}
    )
    source_id: str = response.json()["source"]["id"]
    return source_id


async def test_a_failed_upload_can_be_retried_without_uploading_it_again(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    source_id = await _upload(client)
    await run_worker(FakeTranscriber(error=RATE_LIMITED))
    assert (await client.get(f"/sources/{source_id}")).json()["status"] == "failed"

    response = await client.post(f"/sources/{source_id}/retry")

    assert response.status_code == 202
    assert response.json()["source"]["status"] == "queued"
    assert response.json()["source"]["error"] is None
    assert response.json()["job"]["status"] == "queued"

    transcriber = FakeTranscriber()
    await run_worker(transcriber)

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["error"] is None
    assert len(transcriber.calls) == 1
    assert len((await client.get(f"/sources/{source_id}/transcript")).json()["segments"]) == 2
    assert not any(settings.uploads_dir.iterdir())


async def test_a_youtube_video_whose_download_failed_is_downloaded_again_on_retry(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    added = await client.post(
        "/sources/youtube", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}
    )
    source_id = added.json()["source"]["id"]
    await run_worker(
        FakeTranscriber(), youtube=FakeYouTubeResolver(error=VideoUnavailable("Network hiccup."))
    )

    await client.post(f"/sources/{source_id}/retry")
    resolver = FakeYouTubeResolver()
    await run_worker(FakeTranscriber(), youtube=resolver)

    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["title"] == "Search engines, explained"
    assert resolver.calls == ["dQw4w9WgXcQ"]


async def test_only_a_failed_source_can_be_retried(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    source_id = await _upload(client)

    queued = await client.post(f"/sources/{source_id}/retry")
    await run_worker(FakeTranscriber())
    ready = await client.post(f"/sources/{source_id}/retry")

    assert queued.status_code == 409
    assert ready.status_code == 409
    assert ready.json()["detail"] == "Only a Source whose ingestion failed can be retried."
    assert (await client.get(f"/sources/{source_id}")).json()["status"] == "ready"


async def test_retrying_an_unknown_source_is_not_found(client: httpx.AsyncClient) -> None:
    response = await client.post(f"/sources/{uuid.uuid4()}/retry")

    assert response.status_code == 404


async def test_a_retry_that_cannot_be_queued_fails_again_and_can_be_retried_later(
    client: httpx.AsyncClient,
    settings: Settings,
    make_client: ClientFactory,
    run_worker: WorkerRunner,
) -> None:
    source_id = await _upload(client)
    await run_worker(FakeTranscriber(error=RATE_LIMITED))

    no_queue = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    async with make_client(no_queue) as broken:
        response = await broken.post(f"/sources/{source_id}/retry")
    assert response.status_code == 503

    assert (await client.post(f"/sources/{source_id}/retry")).status_code == 202
    await run_worker(FakeTranscriber())
    assert (await client.get(f"/sources/{source_id}")).json()["status"] == "ready"
