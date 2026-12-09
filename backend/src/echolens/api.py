import functools
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Annotated

import anyio
import asyncpg
from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from opentelemetry.trace import TracerProvider
from pydantic import BaseModel, Field, field_validator, model_validator

from echolens import asking, conversations, db, ingestion, source_collections, telemetry
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.demo import (
    READ_ONLY_DETAIL,
    RateLimiter,
    ReadOnlyMiddleware,
    client_address,
    retry_after,
)
from echolens.embedders import build_embedder
from echolens.embedding import Embedder, EmbeddingError
from echolens.generation import AnswerGenerator, GenerationError
from echolens.generators import build_generators, build_rewriters
from echolens.ingestion import IngestionJob, JobStatus, Source
from echolens.licensing import license_warning
from echolens.queue import IngestionQueue
from echolens.readiness import check_dependencies
from echolens.rerankers import build_reranker
from echolens.reranking import Reranker, RerankingError
from echolens.retrieval import Retriever
from echolens.rewriting import ConversationTurn, QueryRewriter
from echolens.source_collections import Collection
from echolens.sources import SourceKind, SourceRejected, VideoMetadata
from echolens.uploads import EmptyUpload, FileUploadAdapter, NotMedia, UploadTooLarge
from echolens.youtube import (
    NotAYouTubePlaylist,
    NotAYouTubeVideo,
    PlaylistUnavailable,
    YouTubeResolver,
    YtDlpResolver,
    parse_playlist_id,
    parse_video_id,
)

_log = logging.getLogger(__name__)

_REJECTION_STATUS: dict[type[SourceRejected], int] = {
    NotMedia: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    UploadTooLarge: status.HTTP_413_CONTENT_TOO_LARGE,
    EmptyUpload: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NotAYouTubeVideo: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NotAYouTubePlaylist: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PlaylistUnavailable: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


class VideoOut(BaseModel):
    video_id: str
    url: str
    channel: str
    description: str
    published_on: date | None
    duration_seconds: float | None
    license: str | None
    # Set when the video isn't Creative Commons: reusing its content may not be allowed.
    license_warning: str | None


class SourceOut(BaseModel):
    id: uuid.UUID
    kind: SourceKind
    title: str
    language: str | None
    status: JobStatus
    error: str | None
    created_at: datetime
    video: VideoOut | None
    # Who appears in it, extracted from its metadata; empty when unknown.
    hosts: list[str]
    guests: list[str]
    collection_ids: list[uuid.UUID]

    @classmethod
    def of(cls, source: Source) -> "SourceOut":
        return cls(
            id=source.id,
            kind=source.kind,
            title=source.title,
            language=source.language,
            status=source.status,
            error=source.error,
            created_at=source.created_at,
            video=_video_out(source.video),
            hosts=source.speakers.hosts,
            guests=source.speakers.guests,
            collection_ids=source.collection_ids,
        )


def _video_out(video: VideoMetadata | None) -> VideoOut | None:
    if video is None:
        return None
    return VideoOut(
        video_id=video.video_id,
        url=video.url,
        channel=video.channel,
        description=video.description,
        published_on=video.published_on,
        duration_seconds=video.duration_seconds,
        license=video.license,
        license_warning=license_warning(video.license),
    )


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

    @classmethod
    def of(cls, source: Source, job: IngestionJob) -> "IngestionStarted":
        return cls(source=SourceOut.of(source), job=JobOut.of(job))


class PlaylistAdded(BaseModel):
    title: str
    added: list[IngestionStarted]  # new Sources, queued
    existing: list[IngestionStarted]  # videos already in the archive


class SegmentOut(BaseModel):
    start_seconds: float
    end_seconds: float
    text: str


class TranscriptOut(BaseModel):
    source_id: uuid.UUID
    language: str | None
    segments: list[SegmentOut]


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class CollectionOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    source_count: int

    @classmethod
    def of(cls, collection: Collection) -> "CollectionOut":
        return cls(**collection.__dict__)


class DeploymentOut(BaseModel):
    # Every request that could change the archive is refused (the public demo).
    read_only: bool
    example_questions: list[str]


class YouTubeIn(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    collection_id: uuid.UUID | None = None  # the Collection to add it into


# Enough of an earlier answer to tell what a follow-up refers to, without a huge prompt.
_MAX_TURN_ANSWER_CHARS = 2000


class TurnIn(BaseModel):
    """An earlier question in the conversation and the answer it got. A long answer is
    accepted, and only its beginning is used."""

    question: str = Field(max_length=2000)
    answer: str

    @field_validator("answer")
    @classmethod
    def _beginning(cls, answer: str) -> str:
        return answer[:_MAX_TURN_ANSWER_CHARS]


# More Sources than a self-hosted archive holds; the scope is sent with every question.
_MAX_SCOPED_SOURCES = 10_000


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    # Answer only from this Collection's Sources; from the whole archive when None.
    collection_id: uuid.UUID | None = None
    # Answer only from these Sources (none: nothing is found); from the whole archive when
    # None. Not together with `collection_id`.
    source_ids: list[uuid.UUID] | None = Field(default=None, max_length=_MAX_SCOPED_SOURCES)
    # The conversation so far, oldest first; only its last few turns are used. When there
    # is any, the question is a follow-up and is rewritten into a standalone query first.
    history: list[TurnIn] = Field(default_factory=list, max_length=50)
    # A stored conversation to continue: its turns are the history, and the answered
    # question is added to it. Not together with `history`.
    conversation_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_scope_and_one_history(self) -> "AskIn":
        if self.collection_id is not None and self.source_ids is not None:
            raise ValueError("Scope a question to a Collection or to Sources, not both.")
        if self.conversation_id is not None and self.history:
            raise ValueError(
                "A stored conversation brings its own history: send no `history` with it."
            )
        return self


class CitationOut(BaseModel):
    number: int
    source_id: uuid.UUID
    source_title: str
    source_kind: SourceKind
    channel: str | None
    video_id: str | None
    start_seconds: float
    end_seconds: float
    quote: str  # in the Source's language
    # Into the question's language; null when the quote is already in it, or untranslated.
    translated_quote: str | None
    score: float


class ServedByOut(BaseModel):
    provider: str
    model: str


class AnswerOut(BaseModel):
    found: bool
    answer: str
    citations: list[CitationOut]
    # What a follow-up was rewritten into and searched for; null for a first question.
    rewritten_query: str | None
    # The provider and model that generated the answer; null when none was asked.
    served_by: ServedByOut | None

    @classmethod
    def of(cls, answer: asking.Answer) -> "AnswerOut":
        return cls(
            found=answer.found,
            answer=answer.text,
            citations=[CitationOut(**c.__dict__) for c in answer.citations],
            rewritten_query=answer.rewritten_query,
            served_by=ServedByOut(**answer.served_by.__dict__) if answer.served_by else None,
        )


_ASK_STREAM_DESCRIPTION = """\
With `Accept: text/event-stream`, Server-Sent Events: `delta` events, each `{"text": "..."}`, \
the next piece of the answer as it is written; then one `answer` event, the AnswerOut, whose \
`answer` is the final text (it replaces the pieces: when the answer turns out not to be \
found, it is the not-found message). A failure ends the stream with an `error` event, \
`{"detail": "..."}`, instead."""


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _server_sent_events(
    events: AsyncIterator[asking.AnswerDelta | asking.Answer],
) -> AsyncIterator[str]:
    """The Ask stream as Server-Sent Events (see `_ASK_STREAM_DESCRIPTION`)."""
    try:
        async for event in events:
            if isinstance(event, asking.AnswerDelta):
                yield _sse("delta", {"text": event.text})
            else:
                yield _sse("answer", AnswerOut.of(event).model_dump(mode="json"))
    except (EmbeddingError, RerankingError, GenerationError) as exc:
        yield _sse("error", {"detail": str(exc)})
    except Exception:
        # The response has already started (HTTP 200), so the stream must say it failed.
        _log.exception("Answering failed")
        yield _sse("error", {"detail": "Something went wrong while answering."})


def _recent_turns(history: list[TurnIn], turns: int) -> list[ConversationTurn]:
    """The conversation's last `turns` turns, oldest first."""
    recent = history[-turns:] if turns > 0 else []
    return [ConversationTurn(t.question, t.answer) for t in recent]


class ConversationIn(BaseModel):
    # The Sources it starts scoped to; the whole archive when None.
    source_ids: list[uuid.UUID] | None = Field(default=None, max_length=_MAX_SCOPED_SOURCES)


class ConversationOut(BaseModel):
    id: uuid.UUID
    # The first question; empty until one is asked.
    title: str
    # The Sources its last question was scoped to; null for the whole archive.
    source_ids: list[uuid.UUID] | None
    created_at: datetime
    # When a question was last added to it.
    updated_at: datetime
    turn_count: int

    @classmethod
    def of(cls, conversation: conversations.Conversation) -> "ConversationOut":
        return cls(**conversation.__dict__)


class StoredTurnOut(BaseModel):
    question: str
    answer: AnswerOut


class ConversationDetailOut(ConversationOut):
    # Oldest first.
    turns: list[StoredTurnOut]


async def _stored(
    events: AsyncIterator[asking.AnswerDelta | asking.Answer],
    save: Callable[[asking.Answer], Awaitable[None]],
) -> AsyncIterator[asking.AnswerDelta | asking.Answer]:
    """The Ask events, with the Answer saved before it is passed on."""
    async for event in events:
        if isinstance(event, asking.Answer):
            await save(event)
        yield event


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
    generators: Sequence[AnswerGenerator] | None = None,
    youtube: YouTubeResolver | None = None,
    rewriters: Sequence[QueryRewriter] | None = None,
    reranker: Reranker | None = None,
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    """The EchoLens API. Providers default to the configured ones; tests pass fakes. Traces
    go to `tracer_provider`, by default to the configured backend; with none, nowhere."""
    settings = settings or Settings()
    embedder = embedder or build_embedder(settings)
    generators = generators or build_generators(settings)
    rewriters = rewriters or build_rewriters(settings)
    reranker = reranker or build_reranker(settings)
    youtube = youtube or YtDlpResolver(max_duration_seconds=settings.max_video_seconds)
    owned_tracer_provider = None
    if tracer_provider is None:
        tracer_provider = owned_tracer_provider = telemetry.build_tracer_provider(settings)
    tracer = telemetry.tracer(tracer_provider)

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
            if owned_tracer_provider is not None:
                owned_tracer_provider.shutdown()  # sends the spans still waiting

    app = FastAPI(title="EchoLens", version="0.1.0", lifespan=lifespan)
    if settings.read_only:
        # Added before CORS, so CORS wraps it and browsers can read its refusals.
        app.add_middleware(ReadOnlyMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(source_collections.UnknownCollection)
    async def unknown_collection(
        request: Request, exc: source_collections.UnknownCollection
    ) -> JSONResponse:
        return JSONResponse({"detail": "Collection not found."}, status.HTTP_404_NOT_FOUND)

    @app.exception_handler(conversations.UnknownConversation)
    async def unknown_conversation(
        request: Request, exc: conversations.UnknownConversation
    ) -> JSONResponse:
        return JSONResponse({"detail": "Conversation not found."}, status.HTTP_404_NOT_FOUND)

    @app.exception_handler(source_collections.NameTaken)
    async def name_taken(request: Request, exc: source_collections.NameTaken) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status.HTTP_409_CONFLICT)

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

    @app.get("/deployment")
    async def deployment() -> DeploymentOut:
        """What the UI should offer: whether the archive can be changed (the public demo is
        read-only), and the questions to suggest."""
        return DeploymentOut(
            read_only=settings.read_only, example_questions=settings.example_questions
        )

    ask_limiter = RateLimiter(settings.ask_rate_limit) if settings.ask_rate_limit > 0 else None

    def limit_asks(request: Request) -> None:
        if ask_limiter is None:
            return
        wait = ask_limiter.hit(client_address(request, settings.trusted_proxies))
        if wait is not None:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Too many questions: this EchoLens allows {ask_limiter.limit} questions per "
                f"minute per visitor. Try again in {retry_after(wait)} seconds.",
                headers={"Retry-After": retry_after(wait)},
            )

    async def queue(request: Request, source: Source, job: IngestionJob) -> IngestionStarted:
        """Queue a Source's ingestion job; if that fails, the job fails (and can be retried)."""
        try:
            await _queue(request).enqueue(job.id)
        except Exception as exc:
            await ingestion.fail_job(_pool(request), job.id, ingestion.QUEUE_FAILED)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, ingestion.QUEUE_FAILED
            ) from exc
        return IngestionStarted.of(source, job)

    def rejected(exc: SourceRejected) -> HTTPException:
        return HTTPException(_REJECTION_STATUS[type(exc)], str(exc))

    async def require_collection(request: Request, collection_id: uuid.UUID | None) -> None:
        """Fail early, before any media is fetched, for an unknown Collection. (Adding into
        it still fails with UnknownCollection if it is deleted meanwhile.)"""
        if collection_id is not None:
            if await source_collections.get(_pool(request), collection_id) is None:
                raise source_collections.UnknownCollection(collection_id)

    @app.post("/sources", status_code=status.HTTP_202_ACCEPTED)
    async def add_upload(
        request: Request,
        file: UploadFile,
        collection_id: Annotated[uuid.UUID | None, Form()] = None,
    ) -> IngestionStarted:
        """Upload an audio or video file, optionally into a Collection; it is transcribed in
        the background."""
        await require_collection(request, collection_id)
        source_id = uuid.uuid4()
        adapter = FileUploadAdapter(file, max_bytes=settings.max_upload_bytes)
        try:
            media = await adapter.fetch(source_id, settings.uploads_dir)
        except SourceRejected as exc:
            raise rejected(exc) from exc
        try:
            source, job = await ingestion.create_source(
                _pool(request),
                source_id=source_id,
                kind=media.kind,
                title=media.title,
                media_path=media.path,
                collection_id=collection_id,
            )
        except BaseException:
            await anyio.Path(media.path).unlink(missing_ok=True)
            raise
        return await queue(request, source, job)

    @app.post(
        "/sources/youtube",
        status_code=status.HTTP_202_ACCEPTED,
        responses={status.HTTP_200_OK: {"description": "The video is already in the archive."}},
    )
    async def add_youtube_video(
        request: Request, response: Response, body: YouTubeIn
    ) -> IngestionStarted:
        """Add a YouTube video by URL, optionally into a Collection. The worker downloads only
        its audio, transcribes it and deletes it; until then the Source is titled with its URL.

        A video already in the archive is not added again: its Source and latest job are
        returned with 200 instead, and it joins the Collection."""
        video_id = parse_video_id(body.url)
        if video_id is None:
            raise rejected(NotAYouTubeVideo())
        source, job, created = await ingestion.add_youtube_source(
            _pool(request), video_id, body.collection_id
        )
        if not created:
            response.status_code = status.HTTP_200_OK
            return IngestionStarted.of(source, job)
        return await queue(request, source, job)

    @app.post("/sources/youtube/playlist", status_code=status.HTTP_202_ACCEPTED)
    async def add_youtube_playlist(request: Request, body: YouTubeIn) -> PlaylistAdded:
        """Add every video of a YouTube playlist, each as its own Source, optionally into a
        Collection. Videos already in the archive are not added again; they are listed under
        `existing`, and join the Collection."""
        playlist_id = parse_playlist_id(body.url)
        if playlist_id is None:
            raise rejected(NotAYouTubePlaylist())
        await require_collection(request, body.collection_id)
        try:
            playlist = await youtube.list_playlist(playlist_id)
        except SourceRejected as exc:
            raise rejected(exc) from exc
        added: list[IngestionStarted] = []
        existing: list[IngestionStarted] = []
        for video_id in dict.fromkeys(playlist.video_ids):  # each video once, in order
            source, job, created = await ingestion.add_youtube_source(
                _pool(request), video_id, body.collection_id
            )
            if created:
                added.append(await queue(request, source, job))
            else:
                existing.append(IngestionStarted.of(source, job))
        return PlaylistAdded(title=playlist.title, added=added, existing=existing)

    @app.post("/sources/{source_id}/retry", status_code=status.HTTP_202_ACCEPTED)
    async def retry_source(request: Request, source_id: uuid.UUID) -> IngestionStarted:
        """Queue a failed Source's ingestion again, from where its media is: the stored upload
        or audio, or the video's URL."""
        try:
            source, job = await ingestion.retry_source(_pool(request), source_id)
        except LookupError as exc:
            raise _not_found("Source") from exc
        except ingestion.NotRetryable as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        return await queue(request, source, job)

    @app.get("/sources")
    async def list_sources(request: Request) -> list[SourceOut]:
        return [SourceOut.of(s) for s in await ingestion.list_sources(_pool(request))]

    @app.get("/sources/{source_id}")
    async def get_source(request: Request, source_id: uuid.UUID) -> SourceOut:
        source = await ingestion.get_source(_pool(request), source_id)
        if source is None:
            raise _not_found("Source")
        return SourceOut.of(source)

    @app.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_source(request: Request, source_id: uuid.UUID) -> None:
        """Delete a Source and all of its data, so it never shows up in answers again."""
        deleted = await ingestion.delete_source(
            _pool(request),
            request.app.state.index,
            source_id,
            kept_audio_dir=settings.kept_audio_dir,
        )
        if not deleted:
            raise _not_found("Source")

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

    @app.post(
        "/ask",
        response_model=AnswerOut,
        responses={
            200: {"content": {"text/event-stream": {}}, "description": _ASK_STREAM_DESCRIPTION}
        },
    )
    async def ask(request: Request, body: AskIn) -> Response:
        """Answer a question from the archive, from one Collection or from the given Sources,
        with a Citation for every claim. With `Accept: text/event-stream` the answer streams
        as it is written. With a `conversation_id`, the question continues that stored
        conversation and is added to it once answered."""
        question = body.question.strip()
        if not question:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The question is empty.")
        if settings.read_only and body.conversation_id is not None:
            # Storing the answer would change the archive.
            raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY_DETAIL)
        limit_asks(request)
        pool = _pool(request)
        source_ids = set(body.source_ids) if body.source_ids is not None else None
        if body.collection_id is not None:
            source_ids = await source_collections.source_ids(pool, body.collection_id)
        history = _recent_turns(body.history, settings.ask_history_turns)
        conversation_id = body.conversation_id
        if conversation_id is not None:
            stored = await conversations.turns(pool, conversation_id)
            history = _recent_turns(
                [TurnIn(question=t.question, answer=t.answer["answer"]) for t in stored],
                settings.ask_history_turns,
            )
        events = asking.ask_streaming(
            question,
            sources=functools.partial(ingestion.get_cited_sources, _pool(request)),
            retriever=Retriever.configured(
                settings, embedder=embedder, index=request.app.state.index, reranker=reranker
            ),
            generators=generators,
            source_ids=source_ids,
            history=history,
            rewriters=rewriters,
            tracer=tracer,
        )
        if conversation_id is not None:
            scope = sorted(source_ids, key=str) if source_ids is not None else None

            async def save(answer: asking.Answer) -> None:
                await conversations.append_turn(
                    pool,
                    conversation_id,
                    question,
                    AnswerOut.of(answer).model_dump(mode="json"),
                    scope,
                )

            events = _stored(events, save)
        if "text/event-stream" in request.headers.get("accept", ""):
            return StreamingResponse(
                _server_sent_events(events),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        try:
            async for event in events:
                if isinstance(event, asking.Answer):
                    return JSONResponse(AnswerOut.of(event).model_dump(mode="json"))
        except (EmbeddingError, RerankingError, GenerationError) as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
        raise AssertionError("ask_streaming ends with an Answer")

    def collection_name(body: CollectionIn) -> str:
        name = body.name.strip()
        if not name:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The name is empty.")
        return name

    @app.post("/collections", status_code=status.HTTP_201_CREATED)
    async def create_collection(request: Request, body: CollectionIn) -> CollectionOut:
        """Create a named Collection to add Sources to."""
        collection = await source_collections.create(_pool(request), collection_name(body))
        return CollectionOut.of(collection)

    @app.patch("/collections/{collection_id}")
    async def rename_collection(
        request: Request, collection_id: uuid.UUID, body: CollectionIn
    ) -> CollectionOut:
        """Rename a Collection. Names are unique, ignoring case."""
        name = collection_name(body)
        collection = await source_collections.rename(_pool(request), collection_id, name)
        if collection is None:
            raise _not_found("Collection")
        return CollectionOut.of(collection)

    @app.delete("/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_collection(request: Request, collection_id: uuid.UUID) -> None:
        """Delete a Collection. Its Sources stay in the archive."""
        if not await source_collections.delete(_pool(request), collection_id):
            raise _not_found("Collection")

    @app.delete(
        "/collections/{collection_id}/sources/{source_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    async def remove_from_collection(
        request: Request, collection_id: uuid.UUID, source_id: uuid.UUID
    ) -> None:
        """Take a Source out of a Collection. It stays in the archive."""
        if not await source_collections.remove_source(_pool(request), collection_id, source_id):
            raise _not_found("Source in that Collection")

    @app.get("/collections")
    async def list_collections(request: Request) -> list[CollectionOut]:
        """Every Collection, by name, with how many Sources it holds."""
        return [CollectionOut.of(c) for c in await source_collections.list_all(_pool(request))]

    @app.post("/conversations", status_code=status.HTTP_201_CREATED)
    async def create_conversation(request: Request, body: ConversationIn) -> ConversationOut:
        """Start a conversation, to ask questions in with its `id`."""
        return ConversationOut.of(await conversations.create(_pool(request), body.source_ids))

    @app.get("/conversations")
    async def list_conversations(request: Request) -> list[ConversationOut]:
        """Every conversation, the one last asked in first."""
        return [ConversationOut.of(c) for c in await conversations.list_all(_pool(request))]

    @app.get("/conversations/{conversation_id}")
    async def get_conversation(
        request: Request, conversation_id: uuid.UUID
    ) -> ConversationDetailOut:
        """A conversation with its questions and answers, oldest first."""
        conversation = await conversations.get(_pool(request), conversation_id)
        if conversation is None:
            raise _not_found("Conversation")
        stored = await conversations.turns(_pool(request), conversation_id)
        return ConversationDetailOut(
            **ConversationOut.of(conversation).model_dump(),
            turns=[
                StoredTurnOut(question=t.question, answer=AnswerOut.model_validate(t.answer))
                for t in stored
            ],
        )

    @app.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_conversation(request: Request, conversation_id: uuid.UUID) -> None:
        """Delete a conversation and its questions and answers."""
        if not await conversations.delete(_pool(request), conversation_id):
            raise _not_found("Conversation")

    @app.get("/jobs/{job_id}")
    async def get_job(request: Request, job_id: uuid.UUID) -> JobOut:
        job = await ingestion.get_job(_pool(request), job_id)
        if job is None:
            raise _not_found("Job")
        return JobOut.of(job)

    return app
