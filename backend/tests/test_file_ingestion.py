import asyncio
import uuid
from pathlib import Path

import asyncpg
import httpx

from echolens.config import Settings
from echolens.transcription import Transcript, TranscriptionError
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import FakeTranscriber


async def test_uploading_a_file_creates_a_source_with_a_queued_ingestion_job(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/sources", files={"file": ("episode-12.mp3", b"ID3-fake-audio", "audio/mpeg")}
    )

    assert response.status_code == 202
    body = response.json()
    assert body["source"]["title"] == "episode-12.mp3"
    assert body["source"]["kind"] == "upload"
    assert body["source"]["video"] is None
    assert body["source"]["status"] == "queued"
    assert body["job"]["status"] == "queued"

    job = await client.get(f"/jobs/{body['job']['id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "queued"
    assert job.json()["source_id"] == body["source"]["id"]


async def test_ingestion_transcribes_the_upload_into_timestamped_segments(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3-fake-audio", "audio/mpeg")})
    ).json()

    await run_worker(FakeTranscriber())

    job = (await client.get(f"/jobs/{started['job']['id']}")).json()
    assert job["status"] == "ready"
    assert job["error"] is None

    source_id = started["source"]["id"]
    source = (await client.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready"
    assert source["language"] == "en"

    transcript = (await client.get(f"/sources/{source_id}/transcript")).json()
    assert transcript["language"] == "en"
    assert transcript["segments"] == [
        {"start_seconds": 0.0, "end_seconds": 4.2, "text": "Welcome to the show."},
        {
            "start_seconds": 4.2,
            "end_seconds": 9.8,
            "text": "Today we talk about retrieval augmented generation.",
        },
    ]


async def test_audio_is_deleted_once_transcribed(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    await client.post("/sources", files={"file": ("talk.mp3", b"ID3-fake-audio", "audio/mpeg")})
    assert any(settings.uploads_dir.iterdir()), "the upload is stored until it is transcribed"

    await run_worker(FakeTranscriber())

    assert not any(settings.uploads_dir.iterdir())


async def test_failed_transcription_ends_the_job_as_failed_with_a_readable_error(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("broken.mp3", b"not-audio", "audio/mpeg")})
    ).json()

    await run_worker(FakeTranscriber(error=TranscriptionError("The audio could not be decoded.")))

    job = (await client.get(f"/jobs/{started['job']['id']}")).json()
    assert job["status"] == "failed"
    assert job["error"] == "The audio could not be decoded."
    source = (await client.get(f"/sources/{started['source']['id']}")).json()
    assert source["status"] == "failed"
    assert source["error"] == "The audio could not be decoded."


async def test_unexpected_transcriber_crash_still_ends_as_failed(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()

    await run_worker(FakeTranscriber(error=RuntimeError("CUDA out of memory")))

    job = (await client.get(f"/jobs/{started['job']['id']}")).json()
    assert job["status"] == "failed"
    assert job["error"] == "Transcription failed unexpectedly."


async def test_job_reports_transcribing_while_the_transcriber_runs(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()
    job_url = f"/jobs/{started['job']['id']}"
    observed: list[str] = []

    class ObservingTranscriber(FakeTranscriber):
        async def transcribe(self, media_path: Path) -> Transcript:
            observed.append((await client.get(job_url)).json()["status"])
            return await super().transcribe(media_path)

    await run_worker(ObservingTranscriber())

    assert observed == ["transcribing"]
    assert (await client.get(job_url)).json()["status"] == "ready"


async def test_non_media_uploads_are_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/sources", files={"file": ("notes.txt", b"hello", "text/plain")})

    assert response.status_code == 415
    assert (await client.get("/sources")).json() == []


async def test_empty_uploads_are_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/sources", files={"file": ("empty.mp3", b"", "audio/mpeg")})

    assert response.status_code == 422
    assert (await client.get("/sources")).json() == []


async def test_video_files_are_accepted(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/sources", files={"file": ("lecture.mp4", b"\x00\x00\x00 ftypisom", "video/mp4")}
    )

    assert response.status_code == 202


async def test_sources_are_listed_newest_first(client: httpx.AsyncClient) -> None:
    for name in ("first.mp3", "second.mp3"):
        await client.post("/sources", files={"file": (name, b"ID3", "audio/mpeg")})

    titles = [s["title"] for s in (await client.get("/sources")).json()]

    assert titles == ["second.mp3", "first.mp3"]


async def test_unknown_sources_and_jobs_are_not_found(client: httpx.AsyncClient) -> None:
    missing = "00000000-0000-0000-0000-000000000000"

    assert (await client.get(f"/sources/{missing}")).status_code == 404
    assert (await client.get(f"/sources/{missing}/transcript")).status_code == 404
    assert (await client.get(f"/jobs/{missing}")).status_code == 404


async def test_audio_is_kept_for_a_retry_when_transcription_fails(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    await client.post("/sources", files={"file": ("broken.mp3", b"x", "audio/mpeg")})

    await run_worker(FakeTranscriber(error=TranscriptionError("Undecodable.")))

    assert [p.read_bytes() for p in settings.uploads_dir.iterdir()] == [b"x"]


async def test_cancelled_transcription_ends_as_failed(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("long.mp3", b"ID3", "audio/mpeg")})
    ).json()

    await run_worker(FakeTranscriber(error=asyncio.CancelledError()))

    job = (await client.get(f"/jobs/{started['job']['id']}")).json()
    assert job["status"] == "failed"
    assert job["error"] == "Transcription was interrupted."


async def test_jobs_interrupted_by_a_worker_restart_are_marked_failed(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    started = (
        await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
    ).json()
    # Arrange: the previous worker died mid-transcription.
    conn = await asyncpg.connect(settings.database_url)
    try:
        await conn.execute(
            "UPDATE ingestion_jobs SET status = 'transcribing' WHERE id = $1",
            uuid.UUID(started["job"]["id"]),
        )
    finally:
        await conn.close()

    await run_worker(FakeTranscriber())

    job = (await client.get(f"/jobs/{started['job']['id']}")).json()
    assert job["status"] == "failed"
    assert job["error"] == "Transcription was interrupted by a worker restart."


async def test_upload_fails_cleanly_when_the_queue_is_unreachable(
    settings: Settings, make_client: ClientFactory
) -> None:
    no_queue = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    async with make_client(no_queue) as client:
        response = await client.post("/sources", files={"file": ("talk.mp3", b"ID3", "audio/mpeg")})
        sources = (await client.get("/sources")).json()

    assert response.status_code == 503
    assert [(s["status"], s["error"]) for s in sources] == [
        ("failed", "Could not queue the recording for transcription. Please try again.")
    ]
    assert len(list(settings.uploads_dir.iterdir())) == 1, "kept for a retry"


async def test_oversized_uploads_are_rejected(
    settings: Settings, make_client: ClientFactory
) -> None:
    small_limit = settings.model_copy(update={"max_upload_bytes": 10})
    async with make_client(small_limit) as client:
        response = await client.post(
            "/sources", files={"file": ("big.mp3", b"x" * 11, "audio/mpeg")}
        )
        sources = (await client.get("/sources")).json()

    assert response.status_code == 413
    assert sources == []
    assert not any(settings.uploads_dir.iterdir())


async def test_media_sent_as_generic_binary_is_recognised_by_extension(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/sources", files={"file": ("episode.m4a", b"\x00ftypM4A", "application/octet-stream")}
    )

    assert response.status_code == 202
