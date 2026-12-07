import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import anyio
import asyncpg
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from echolens import asking, db, ingestion
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.embedders import build_embedder
from echolens.embedding import Embedder, EmbeddingError
from echolens.generation import AnswerGenerator, GenerationError
from echolens.generators import build_generator
from echolens.ingestion import IngestionJob, JobStatus, Source, SourceKind
from echolens.queue import IngestionQueue
from echolens.readiness import check_dependencies
from echolens.uploads import (
    EmptyUpload,
    FileUploadAdapter,
    NotMedia,
    SourceAdapter,
    UploadRejected,
    UploadTooLarge,
)

_REJECTION_STATUS: dict[type[UploadRejected], int] = {
    NotMedia: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    UploadTooLarge: status.HTTP_413_CONTENT_TOO_LARGE,
    EmptyUpload: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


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


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class CitationOut(BaseModel):
    number: int
    source_id: uuid.UUID
    source_title: str
    start_seconds: float
    end_seconds: float
    quote: str
    score: float


class AnswerOut(BaseModel):
    found: bool
    answer: str
    citations: list[CitationOut]


def _pool(request: Request) -> asyncpg.Pool:
    pool: asyncpg.Pool = request.app.state.pool
    return pool


def _queue(request: Request) -> IngestionQueue:
    ingestion_queue: IngestionQueue = request.app.state.queue
    return ingestion_queue


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found.")


def create_app(
    settings: Settings | None = None,
    *,
    embedder: Embedder | None = None,
    generator: AnswerGenerator | None = None,
) -> FastAPI:
    """The EchoLens API. Providers default to the configured ones; tests pass fakes."""
    settings = settings or Settings()
    embedder = embedder or build_embedder(settings)
    generator = generator or build_generator(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.pool = await db.create_pool(settings.database_url)
        app.state.queue = IngestionQueue(settings)
        app.state.index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
        try:
            yield
        finally:
            await app.state.index.close()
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

    async def start_ingestion(request: Request, adapter: SourceAdapter) -> IngestionStarted:
        """Fetch a Source's media, record it and queue its ingestion job."""
        pool = _pool(request)
        source_id = uuid.uuid4()
        try:
            media = await adapter.fetch(source_id, settings.uploads_dir)
        except UploadRejected as exc:
            raise HTTPException(_REJECTION_STATUS[type(exc)], str(exc)) from exc

        try:
            source, job = await ingestion.create_source(
                pool, source_id=source_id, kind=media.kind, title=media.title, media_path=media.path
            )
        except BaseException:
            await anyio.Path(media.path).unlink(missing_ok=True)
            raise

        try:
            await _queue(request).enqueue(job.id)
        except Exception as exc:
            await ingestion.fail_job(pool, job.id, ingestion.QUEUE_FAILED)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, ingestion.QUEUE_FAILED
            ) from exc
        return IngestionStarted(source=SourceOut.of(source), job=JobOut.of(job))

    @app.post("/sources", status_code=status.HTTP_202_ACCEPTED)
    async def add_upload(request: Request, file: UploadFile) -> IngestionStarted:
        """Upload an audio or video file; it is transcribed in the background."""
        return await start_ingestion(
            request, FileUploadAdapter(file, max_bytes=settings.max_upload_bytes)
        )

    @app.get("/sources")
    async def list_sources(request: Request) -> list[SourceOut]:
        return [SourceOut.of(s) for s in await ingestion.list_sources(_pool(request))]

    @app.get("/sources/{source_id}")
    async def get_source(request: Request, source_id: uuid.UUID) -> SourceOut:
        source = await ingestion.get_source(_pool(request), source_id)
        if source is None:
            raise _not_found("Source")
        return SourceOut.of(source)

    @app.get("/sources/{source_id}/transcript")
    async def get_transcript(request: Request, source_id: uuid.UUID) -> TranscriptOut:
        source = await ingestion.get_source(_pool(request), source_id)
        if source is None:
            raise _not_found("Source")
        segments = await ingestion.get_segments(_pool(request), source_id)
        return TranscriptOut(
            source_id=source.id,
            language=source.language,
            segments=[SegmentOut(**s.__dict__) for s in segments],
        )

    @app.post("/ask")
    async def ask(request: Request, body: AskIn) -> AnswerOut:
        """Answer a question from the archive, with a Citation for every claim."""
        question = body.question.strip()
        if not question:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The question is empty.")
        try:
            answer = await asking.ask(
                question,
                pool=_pool(request),
                embedder=embedder,
                index=request.app.state.index,
                generator=generator,
                top_k=settings.ask_top_k,
                min_score=settings.ask_min_score,
            )
        except (EmbeddingError, GenerationError) as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
        return AnswerOut(
            found=answer.found,
            answer=answer.text,
            citations=[CitationOut(**c.__dict__) for c in answer.citations],
        )

    @app.get("/jobs/{job_id}")
    async def get_job(request: Request, job_id: uuid.UUID) -> JobOut:
        job = await ingestion.get_job(_pool(request), job_id)
        if job is None:
            raise _not_found("Job")
        return JobOut.of(job)

    return app
