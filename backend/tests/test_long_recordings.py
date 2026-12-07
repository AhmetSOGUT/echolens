"""Long recordings: audio over the transcription provider's upload limit is split into parts,
and the keep-audio setting."""

import io
import itertools
import uuid
import wave
from pathlib import Path

import asyncpg
import av
import httpx
import pytest

from echolens.config import Settings
from echolens.transcription import Transcript, TranscriptSegment
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import FakeTranscriber

SAMPLE_RATE = 16_000
LIMIT_BYTES = 100_000


def _silent_wav(seconds: int) -> bytes:
    """A mono 16-bit WAV (32 KB per second)."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(b"\x00\x00" * seconds * SAMPLE_RATE)
    return buffer.getvalue()


class WholeFileTranscriber(FakeTranscriber):
    """Enforces an upload limit and returns one Transcript Segment spanning the whole file it
    was given, so the segments of the parts must tile the recording's timeline."""

    async def transcribe(self, media_path: Path) -> Transcript:
        await super().transcribe(media_path)
        with av.open(str(media_path)) as container:
            stream = container.streams.audio[0]
            samples = sum(frame.samples for frame in container.decode(stream))
            seconds = samples / stream.rate
        return Transcript(
            language="en", segments=[TranscriptSegment(0.0, seconds, f"part {len(self.calls)}")]
        )


async def _upload(client: httpx.AsyncClient, name: str, content: bytes) -> dict[str, str]:
    response = await client.post("/sources", files={"file": (name, content, "audio/wav")})
    assert response.status_code == 202
    body = response.json()
    return {"source_id": body["source"]["id"], "job_id": body["job"]["id"]}


async def test_a_recording_over_the_providers_limit_is_transcribed_in_parts_on_one_timeline(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    started = await _upload(client, "long-episode.wav", _silent_wav(seconds=60))  # ~1.9 MB
    transcriber = WholeFileTranscriber(max_file_bytes=LIMIT_BYTES)

    await run_worker(transcriber)

    job = (await client.get(f"/jobs/{started['job_id']}")).json()
    assert job["error"] is None
    assert job["status"] == "ready"
    assert len(transcriber.calls) > 1
    assert all(size <= LIMIT_BYTES for size in transcriber.sizes)

    transcript = (await client.get(f"/sources/{started['source_id']}/transcript")).json()
    segments = transcript["segments"]
    assert [s["text"] for s in segments] == [f"part {n}" for n in range(1, len(segments) + 1)]
    assert segments[0]["start_seconds"] == 0.0
    for previous, current in itertools.pairwise(segments):
        assert current["start_seconds"] == pytest.approx(previous["end_seconds"], abs=0.05)
    assert segments[-1]["end_seconds"] == pytest.approx(60.0, abs=0.1)
    assert not any(settings.uploads_dir.iterdir()), "the upload and its parts are deleted"


async def test_a_recording_within_the_providers_limit_is_sent_as_it_is(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    audio = _silent_wav(seconds=2)
    await _upload(client, "short.wav", audio)
    transcriber = FakeTranscriber(max_file_bytes=LIMIT_BYTES)

    await run_worker(transcriber)

    assert transcriber.sizes == [len(audio)]
    assert transcriber.calls[0].suffix == ".wav"


async def test_an_undecodable_file_over_the_limit_fails_with_a_readable_error(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> None:
    started = await _upload(client, "broken.wav", b"not audio at all" * 10_000)

    await run_worker(FakeTranscriber(max_file_bytes=LIMIT_BYTES))

    job = (await client.get(f"/jobs/{started['job_id']}")).json()
    assert job["status"] == "failed"
    assert job["error"] == "The audio could not be decoded."


async def test_keep_audio_keeps_the_audio_file_after_ingestion(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    settings = settings.model_copy(update={"keep_audio": True})
    audio = _silent_wav(seconds=2)
    async with make_client(settings) as client:
        started = await _upload(client, "keep-me.wav", audio)

        await run_worker(FakeTranscriber(), settings=settings)

        job = (await client.get(f"/jobs/{started['job_id']}")).json()
        assert job["status"] == "ready"
    kept = settings.kept_audio_dir / f"{started['source_id']}.wav"
    assert kept.read_bytes() == audio
    assert not any(settings.uploads_dir.iterdir())


async def test_audio_is_not_kept_by_default(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    assert settings.keep_audio is False
    await _upload(client, "talk.wav", _silent_wav(seconds=2))

    await run_worker(FakeTranscriber())

    assert not settings.kept_audio_dir.exists()
    assert not any(settings.uploads_dir.iterdir())


async def test_parts_left_by_a_worker_killed_mid_split_are_deleted(
    client: httpx.AsyncClient, settings: Settings, run_worker: WorkerRunner
) -> None:
    started = await _upload(client, "long-episode.wav", _silent_wav(seconds=2))
    # Arrange: the previous worker died while splitting the upload into parts.
    (upload,) = settings.uploads_dir.iterdir()
    parts_dir = upload.with_name(f"{upload.name}.parts")
    parts_dir.mkdir()
    (parts_dir / "long-episode.part000.ogg").write_bytes(b"OggS")
    conn = await asyncpg.connect(settings.database_url)
    try:
        await conn.execute(
            "UPDATE ingestion_jobs SET status = 'transcribing' WHERE id = $1",
            uuid.UUID(started["job_id"]),
        )
    finally:
        await conn.close()

    await run_worker(FakeTranscriber())

    job = (await client.get(f"/jobs/{started['job_id']}")).json()
    assert job["status"] == "failed"
    assert not parts_dir.exists()
    assert list(settings.uploads_dir.iterdir()) == [upload], "the upload is kept for a retry"
