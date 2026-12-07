"""Deleting a Source removes everything EchoLens holds about it."""

from collections.abc import Sequence

import httpx
from qdrant_client import AsyncQdrantClient, models

from echolens.config import Settings
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeEmbedder, FakeTranscriber

QUESTION = "Where does Qdrant keep embeddings?"


async def _upload(client: httpx.AsyncClient, title: str = "talk.mp3") -> str:
    response = await client.post("/sources", files={"file": (title, b"ID3", "audio/mpeg")})
    assert response.status_code == 202
    source_id: str = response.json()["source"]["id"]
    return source_id


async def _indexed_chunks(settings: Settings, source_id: str) -> int:
    """How many of the Source's chunks Qdrant holds. Asking can't tell: it already ignores
    chunks whose Source is gone, so the index is checked directly."""
    qdrant = AsyncQdrantClient(url=settings.qdrant_url)
    try:
        result = await qdrant.count(
            settings.qdrant_collection,
            count_filter=models.Filter(
                must=[
                    models.FieldCondition(key="source_id", match=models.MatchValue(value=source_id))
                ]
            ),
        )
    finally:
        await qdrant.close()
    return result.count


async def test_a_deleted_source_is_gone_and_never_cited_again(
    client: httpx.AsyncClient, run_worker: WorkerRunner, settings: Settings
) -> None:
    source_id = await _upload(client)
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))
    assert (await client.post("/ask", json={"question": QUESTION})).json()["found"] is True
    assert await _indexed_chunks(settings, source_id) > 0

    response = await client.delete(f"/sources/{source_id}")

    assert response.status_code == 204
    assert (await client.get(f"/sources/{source_id}")).status_code == 404
    assert (await client.get(f"/sources/{source_id}/transcript")).status_code == 404
    assert (await client.get("/sources")).json() == []
    assert await _indexed_chunks(settings, source_id) == 0
    assert (await client.post("/ask", json={"question": QUESTION})).json()["found"] is False


async def test_deleting_a_source_leaves_the_others(
    client: httpx.AsyncClient, run_worker: WorkerRunner, settings: Settings
) -> None:
    deleted = await _upload(client, "a.mp3")
    kept = await _upload(client, "b.mp3")
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))

    await client.delete(f"/sources/{deleted}")

    assert [s["id"] for s in (await client.get("/sources")).json()] == [kept]
    assert await _indexed_chunks(settings, kept) > 0
    [citation] = (await client.post("/ask", json={"question": QUESTION})).json()["citations"]
    assert citation["source_id"] == kept


async def test_deleting_a_source_takes_it_out_of_its_collections(
    client: httpx.AsyncClient,
) -> None:
    collection = (await client.post("/collections", json={"name": "Talks"})).json()
    source = (
        await client.post(
            "/sources",
            files={"file": ("talk.mp3", b"ID3", "audio/mpeg")},
            data={"collection_id": collection["id"]},
        )
    ).json()["source"]

    await client.delete(f"/sources/{source['id']}")

    assert [c["source_count"] for c in (await client.get("/collections")).json()] == [0]


async def test_deleting_an_unknown_source_is_not_found(client: httpx.AsyncClient) -> None:
    response = await client.delete("/sources/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404


async def test_deleting_a_source_not_yet_transcribed_deletes_its_upload(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source_id = await _upload(client)
    assert any(settings.uploads_dir.iterdir())

    await client.delete(f"/sources/{source_id}")

    assert not any(settings.uploads_dir.iterdir())


async def test_deleting_a_source_deletes_its_kept_audio(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    settings = settings.model_copy(update={"keep_audio": True})
    async with make_client(settings) as client:
        source_id = await _upload(client)
        await run_worker(FakeTranscriber(transcript=SEARCH_TALK), settings=settings)
        assert any(settings.kept_audio_dir.glob(f"{source_id}.*"))

        await client.delete(f"/sources/{source_id}")

    assert not any(settings.kept_audio_dir.glob(f"{source_id}.*"))


class _DeletingEmbedder(FakeEmbedder):
    """Deletes the Source through the API while the worker is embedding its chunks."""

    def __init__(self, client: httpx.AsyncClient, source_id: str) -> None:
        super().__init__()
        self.client = client
        self.source_id = source_id

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        assert (await self.client.delete(f"/sources/{self.source_id}")).status_code == 204
        return await super().embed_documents(texts)


async def test_a_source_deleted_while_it_is_indexed_leaves_no_chunks_behind(
    client: httpx.AsyncClient, run_worker: WorkerRunner, settings: Settings
) -> None:
    source_id = await _upload(client)

    await run_worker(
        FakeTranscriber(transcript=SEARCH_TALK), embedder=_DeletingEmbedder(client, source_id)
    )

    assert (await client.get("/sources")).json() == []
    assert await _indexed_chunks(settings, source_id) == 0
