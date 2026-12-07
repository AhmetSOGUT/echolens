import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import asyncpg
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from echolens import db, ingestion
from echolens.config import Settings
from echolens.ingestion import IngestionJob, JobStatus, Source, SourceKind
from echolens.queue import IngestionQueue
from echolens.readiness import check_dependencies
from echolens.uploads import UploadRejected, store_upload


class SourceOut(BaseModel):
    id: uuid.UUID
    kind: SourceKind
    title: str
    language: str | None
    status: JobStatus
    error: str | None
    created_at: datetime

    @classmethod
    def of(cls, source: Source) -> "SourceOut":
        return cls(**source.__dict__)


class JobOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    status: JobStatus
    error: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, job: IngestionJob) -> "JobOut":
        return cls(**job.__dict__)


class IngestionStarted(BaseModel):
    source: SourceOut
    job: JobOut


class SegmentOut(BaseModel):
    start_seconds: float
    end_seconds: float
    text: str


class TranscriptOut(BaseModel):
    source_id: uuid.UUID
    language: str | None
    segments: list[SegmentOut]


def _pool(request: Request) -> asyncpg.Pool:
    pool: asyncpg.Pool = request.app.state.pool
    return pool


def _queue(request: Request) -> IngestionQueue:
    ingestion_queue: IngestionQueue = request.app.state.queue
    return ingestion_queue


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.pool = await db.create_pool(settings.database_url)
        app.state.queue = IngestionQueue(settings)
        try:
            yield
        finally:
            await app.state.queue.aclose()
            await app.state.pool.close()

    app = FastAPI(title="EchoLens", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Liveness: the API process is up."""
        return {"status": "ok"}

    @app.get("/ready")
    async def ready(response: Response) -> dict[str, object]:
        """Readiness: every dependency (database, vector store, queue) is reachable."""
        checks = await check_dependencies(settings)
        is_ready = all(result == "ok" for result in checks.values())
        if not is_ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "ready" if is_ready else "not_ready", "checks": checks}

    @app.post("/sources", status_code=status.HTTP_202_ACCEPTED)
    async def add_upload(request: Request, file: UploadFile) -> IngestionStarted:
        """Upload an audio or video file; it is transcribed in the background."""
        source_id = uuid.uuid4()
        try:
            title, media_path = await store_upload(
                file,
                source_id=source_id,
                uploads_dir=settings.uploads_dir,
                max_bytes=settings.max_upload_bytes,
            )
        except UploadRejected as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc

        source, job = await ingestion.create_source(
            _pool(request), source_id=source_id, kind="upload", title=title, media_path=media_path
        )
        await _queue(request).enqueue(job.id)
        return IngestionStarted(source=SourceOut.of(source), job=JobOut.of(job))

    @app.get("/sources")
    async def list_sources(request: Request) -> list[SourceOut]:
        return [SourceOut.of(s) for s in await ingestion.list_sources(_pool(request))]

    @app.get("/sources/{source_id}")
    async def get_source(request: Request, source_id: uuid.UUID) -> SourceOut:
        source = await ingestion.get_source(_pool(request), source_id)
        if source is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found.")
        return SourceOut.of(source)

    @app.get("/sources/{source_id}/transcript")
    async def get_transcript(request: Request, source_id: uuid.UUID) -> TranscriptOut:
        source = await ingestion.get_source(_pool(request), source_id)
        if source is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found.")
        segments = await ingestion.get_segments(_pool(request), source_id)
        return TranscriptOut(
            source_id=source.id,
            language=source.language,
            segments=[SegmentOut(**s.__dict__) for s in segments],
        )

    @app.get("/jobs/{job_id}")
    async def get_job(request: Request, job_id: uuid.UUID) -> JobOut:
        job = await ingestion.get_job(_pool(request), job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
        return JobOut.of(job)

    return app
