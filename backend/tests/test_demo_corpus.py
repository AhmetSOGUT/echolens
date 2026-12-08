"""The demo corpus (#20): the archive's recordings become an evaluation corpus, golden
questions (follow-ups too) are drafted over it, and the archive travels to the demo
deployment as a pre-built bundle."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from echolens import db
from echolens.archive import ArchiveImportError, export_archive, import_archive
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.evaluation import (
    Corpus,
    CorpusSource,
    ExpectedPassage,
    corpus_from_archive,
    draft_questions,
    load_corpus,
    save_corpus,
)
from echolens.rewriting import ConversationTurn
from echolens.speakers import Speakers
from echolens.transcription import Transcript, TranscriptSegment
from tests.conftest import ClientFactory, WorkerRunner, _truncate_tables
from tests.fakes import (
    FakeDrafter,
    FakeSpeakerExtractor,
    FakeTranscriber,
    FakeYouTubeResolver,
)

TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(0.0, 20.0, "Qdrant keeps embeddings in collections."),
        TranscriptSegment(20.0, 50.0, "Hybrid search adds exact terms to meaning."),
    ],
)


async def _add(client: httpx.AsyncClient, video_id: str) -> str:
    response = await client.post(
        "/sources/youtube", json={"url": f"https://www.youtube.com/watch?v={video_id}"}
    )
    assert response.status_code == 202
    source_id: str = response.json()["source"]["id"]
    return source_id


async def test_the_archives_ready_recordings_become_an_evaluation_corpus(
    settings: Settings, client: httpx.AsyncClient, run_worker: WorkerRunner, tmp_path: Path
) -> None:
    await _add(client, "aaaaaaaaaaa")
    await _add(client, "bbbbbbbbbbb")
    youtube = FakeYouTubeResolver(
        titles={"aaaaaaaaaaa": "How vector search works"},
        licenses={"bbbbbbbbbbb": None},  # refused under cc-only: it fails, and is left out
    )
    await run_worker(
        FakeTranscriber(transcript=TALK),
        youtube=youtube,
        speaker_extractor=FakeSpeakerExtractor(Speakers(hosts=["Cindy Cohn"], guests=[])),
        settings=settings.model_copy(update={"license_policy": "cc-only"}),
    )

    pool = await db.create_pool(settings.database_url)
    try:
        corpus = await corpus_from_archive(pool)
    finally:
        await pool.close()

    [source] = corpus.sources
    assert source.key == "aaaaaaaaaaa"  # the video id: stable, and how the demo names it
    assert source.title == "How vector search works"
    assert source.language == "en"
    assert source.hosts == ["Cindy Cohn"]
    assert source.segments == TALK.segments

    save_corpus(corpus, tmp_path / "corpus.json")
    assert load_corpus(tmp_path / "corpus.json") == corpus


async def test_follow_ups_are_drafted_with_the_turn_before_them_and_a_standalone_form() -> None:
    corpus = Corpus(
        sources=[
            CorpusSource(
                key="talk",
                title="A talk",
                language="en",
                segments=[
                    TranscriptSegment(i * 50.0, (i + 1) * 50.0, f"Sentence number {i} here.")
                    for i in range(4)
                ],
            )
        ]
    )

    drafted = await draft_questions(
        corpus, drafters=[FakeDrafter()], per_source=2, follow_ups_per_source=1, language="tr"
    )

    plain = [q for q in drafted.questions if not q.history]
    [follow_up] = [q for q in drafted.questions if q.history]
    assert len(plain) == 2
    assert follow_up.id == "talk-follow-up-1"
    # The fake drafts about the passage's first three words.
    assert follow_up.history == [
        ConversationTurn("[tr] Tell me about Sentence number 1", "[tr] It says Sentence number 1.")
    ]
    assert follow_up.question == "[tr] And what else about it?"
    assert follow_up.standalone == "[tr] What else about Sentence number 1?"
    assert follow_up.expected == [ExpectedPassage("talk", 50.0, 100.0)]
    assert not follow_up.reviewed
    # The follow-up asks about a passage no plain question already expects.
    assert follow_up.expected[0] not in [e for q in plain for e in q.expected]


@pytest.fixture
async def demo_settings(settings: Settings) -> AsyncIterator[Settings]:
    """The demo deployment's settings: the same services, its own index."""
    demo = settings.model_copy(update={"qdrant_collection": f"{settings.qdrant_collection}-demo"})
    yield demo
    index = ChunkIndex(url=demo.qdrant_url, collection=demo.qdrant_collection)
    await index.drop()
    await index.close()


async def _snapshot(client: httpx.AsyncClient) -> tuple[object, object, object]:
    """What a visitor sees: the library, the Collections and an answer with its citations."""
    sources = (await client.get("/sources")).json()
    for source in sources:
        del source["created_at"]
    collections = (await client.get("/collections")).json()
    answer = (await client.post("/ask", json={"question": "Where are embeddings kept?"})).json()
    return sources, collections, answer


async def test_an_exported_archive_imported_into_an_empty_deployment_answers_the_same(
    settings: Settings,
    demo_settings: Settings,
    make_client: ClientFactory,
    run_worker: WorkerRunner,
    tmp_path: Path,
) -> None:
    async with make_client(settings) as client:
        collection = (await client.post("/collections", json={"name": "EFF"})).json()
        await client.post(
            "/sources/youtube",
            json={
                "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa",
                "collection_id": collection["id"],
            },
        )
        await _add(client, "bbbbbbbbbbb")
        await run_worker(
            FakeTranscriber(transcript=TALK),
            speaker_extractor=FakeSpeakerExtractor(Speakers(hosts=["Cindy Cohn"], guests=[])),
        )
        before = await _snapshot(client)
    assert before[2]["found"] is True  # type: ignore[index]

    pool = await db.create_pool(settings.database_url)
    index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
    try:
        exported = await export_archive(
            pool, index, embedding_model="fake", path=tmp_path / "demo.jsonl.gz"
        )
    finally:
        await index.close()
        await pool.close()
    assert exported == 2

    # A fresh deployment: an empty archive and index.
    await _truncate_tables(settings.database_url)
    pool = await db.create_pool(demo_settings.database_url)
    index = ChunkIndex(url=demo_settings.qdrant_url, collection=demo_settings.qdrant_collection)
    try:
        # Importing embeds nothing: the bundle carries the vectors.
        imported = await import_archive(
            pool, index, embedding_model="fake", path=tmp_path / "demo.jsonl.gz"
        )
    finally:
        await index.close()
        await pool.close()
    assert imported == 2

    async with make_client(demo_settings) as client:
        after = await _snapshot(client)
    assert after == before


async def test_an_archive_is_imported_only_into_an_empty_archive_with_the_same_embedding_model(
    settings: Settings, client: httpx.AsyncClient, run_worker: WorkerRunner, tmp_path: Path
) -> None:
    await _add(client, "aaaaaaaaaaa")
    await run_worker(FakeTranscriber(transcript=TALK))
    bundle = tmp_path / "demo.jsonl.gz"
    pool = await db.create_pool(settings.database_url)
    index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
    try:
        await export_archive(pool, index, embedding_model="BAAI/bge-m3", path=bundle)

        with pytest.raises(ArchiveImportError, match="isn't empty"):
            await import_archive(pool, index, embedding_model="BAAI/bge-m3", path=bundle)

        await _truncate_tables(settings.database_url)
        with pytest.raises(ArchiveImportError, match=r"BAAI/bge-m3.*gemini-embedding-001"):
            await import_archive(pool, index, embedding_model="gemini-embedding-001", path=bundle)
        assert (await client.get("/sources")).json() == []  # nothing was imported
    finally:
        await index.close()
        await pool.close()
