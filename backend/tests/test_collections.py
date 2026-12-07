import httpx

from echolens.config import Settings
from echolens.youtube import Playlist
from tests.conftest import ClientFactory, WorkerRunner
from tests.fakes import SEARCH_TALK, FakeGenerator, FakeTranscriber, FakeYouTubeResolver

UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"
PLAYLIST_ID = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"


async def _collection(client: httpx.AsyncClient, name: str = "AI Podcasts") -> str:
    response = await client.post("/collections", json={"name": name})
    assert response.status_code == 201
    collection_id: str = response.json()["id"]
    return collection_id


async def _upload(
    client: httpx.AsyncClient, title: str = "talk.mp3", collection_id: str | None = None
) -> httpx.Response:
    return await client.post(
        "/sources",
        files={"file": (title, b"ID3", "audio/mpeg")},
        data={"collection_id": collection_id} if collection_id else None,
    )


QUESTION = "Where does Qdrant keep embeddings?"


async def _two_collections_with_the_same_talk(
    client: httpx.AsyncClient, run_worker: WorkerRunner
) -> dict[str, tuple[str, str]]:
    """The same talk, ingested once into each of two Collections, so either could answer.
    Returns Collection name: (Collection id, Source id)."""
    ids = {}
    for name in ("AI Podcasts", "Courses"):
        collection_id = await _collection(client, name)
        source = (await _upload(client, f"{name}.mp3", collection_id)).json()["source"]
        ids[name] = (collection_id, source["id"])
    await run_worker(FakeTranscriber(transcript=SEARCH_TALK))
    return ids


async def _ask(client: httpx.AsyncClient, collection_id: str | None = None) -> httpx.Response:
    body: dict[str, str] = {"question": QUESTION}
    if collection_id is not None:
        body["collection_id"] = collection_id
    return await client.post("/ask", json=body)


async def _source_counts(client: httpx.AsyncClient) -> dict[str, int]:
    return {c["name"]: c["source_count"] for c in (await client.get("/collections")).json()}


async def test_a_created_collection_is_listed(client: httpx.AsyncClient) -> None:
    response = await client.post("/collections", json={"name": "  AI Podcasts "})

    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "AI Podcasts"
    assert created["source_count"] == 0
    listed = (await client.get("/collections")).json()
    assert [(c["id"], c["name"]) for c in listed] == [(created["id"], "AI Podcasts")]


async def test_two_collections_cannot_share_a_name(client: httpx.AsyncClient) -> None:
    await client.post("/collections", json={"name": "AI Podcasts"})

    response = await client.post("/collections", json={"name": "ai podcasts"})

    assert response.status_code == 409
    assert response.json()["detail"] == "A Collection named 'ai podcasts' already exists."


async def test_blank_collection_names_are_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/collections", json={"name": "   "})

    assert response.status_code == 422


async def test_a_collection_can_be_renamed(client: httpx.AsyncClient) -> None:
    created = (await client.post("/collections", json={"name": "AI Podcasts"})).json()

    response = await client.patch(f"/collections/{created['id']}", json={"name": "ML Podcasts"})

    assert response.status_code == 200
    assert response.json()["name"] == "ML Podcasts"
    assert [c["name"] for c in (await client.get("/collections")).json()] == ["ML Podcasts"]


async def test_renaming_to_a_taken_name_is_a_conflict(client: httpx.AsyncClient) -> None:
    await client.post("/collections", json={"name": "AI Podcasts"})
    courses = (await client.post("/collections", json={"name": "Courses"})).json()

    response = await client.patch(f"/collections/{courses['id']}", json={"name": "AI PODCASTS"})

    assert response.status_code == 409


async def test_renaming_an_unknown_collection_is_not_found(client: httpx.AsyncClient) -> None:
    response = await client.patch(f"/collections/{UNKNOWN_ID}", json={"name": "x"})

    assert response.status_code == 404


async def test_an_upload_can_be_added_into_a_collection(client: httpx.AsyncClient) -> None:
    collection_id = await _collection(client)

    response = await _upload(client, collection_id=collection_id)

    assert response.status_code == 202
    source = response.json()["source"]
    assert source["collection_ids"] == [collection_id]
    listed = (await client.get(f"/sources/{source['id']}")).json()
    assert listed["collection_ids"] == [collection_id]
    assert await _source_counts(client) == {"AI Podcasts": 1}


async def test_a_source_added_without_a_collection_is_in_none(client: httpx.AsyncClient) -> None:
    source = (await _upload(client)).json()["source"]

    assert source["collection_ids"] == []


async def test_adding_into_an_unknown_collection_is_rejected_and_stores_nothing(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    response = await _upload(client, collection_id=UNKNOWN_ID)

    assert response.status_code == 404
    assert response.json()["detail"] == "Collection not found."
    assert (await client.get("/sources")).json() == []
    assert not settings.uploads_dir.exists() or not any(settings.uploads_dir.iterdir())


async def test_a_youtube_video_can_be_added_into_a_collection(client: httpx.AsyncClient) -> None:
    collection_id = await _collection(client)

    response = await client.post(
        "/sources/youtube",
        json={"url": "https://youtu.be/dQw4w9WgXcQ", "collection_id": collection_id},
    )

    assert response.status_code == 202
    assert response.json()["source"]["collection_ids"] == [collection_id]


async def test_a_video_already_in_the_archive_joins_the_collection_it_is_added_into(
    client: httpx.AsyncClient,
) -> None:
    podcasts = await _collection(client, "AI Podcasts")
    courses = await _collection(client, "Courses")
    url = "https://youtu.be/dQw4w9WgXcQ"
    await client.post("/sources/youtube", json={"url": url, "collection_id": podcasts})

    response = await client.post("/sources/youtube", json={"url": url, "collection_id": courses})

    assert response.status_code == 200  # not added again...
    # ...but now in both Collections.
    assert set(response.json()["source"]["collection_ids"]) == {podcasts, courses}
    assert await _source_counts(client) == {"AI Podcasts": 1, "Courses": 1}


async def test_every_video_of_a_playlist_is_added_into_the_collection(
    settings: Settings, make_client: ClientFactory
) -> None:
    youtube = FakeYouTubeResolver(
        playlists={PLAYLIST_ID: Playlist(title="Talks", video_ids=["aaaaaaaaaaa", "bbbbbbbbbbb"])}
    )
    async with make_client(settings, youtube=youtube) as client:
        collection_id = await _collection(client)
        await client.post("/sources/youtube", json={"url": "https://youtu.be/aaaaaaaaaaa"})

        body = (
            await client.post(
                "/sources/youtube/playlist",
                json={
                    "url": f"https://www.youtube.com/playlist?list={PLAYLIST_ID}",
                    "collection_id": collection_id,
                },
            )
        ).json()

        [added] = body["added"]
        [existing] = body["existing"]
        assert added["source"]["collection_ids"] == [collection_id]
        assert existing["source"]["collection_ids"] == [collection_id]
        assert await _source_counts(client) == {"AI Podcasts": 2}


async def test_a_source_can_be_removed_from_a_collection(client: httpx.AsyncClient) -> None:
    collection_id = await _collection(client)
    source = (await _upload(client, collection_id=collection_id)).json()["source"]

    response = await client.delete(f"/collections/{collection_id}/sources/{source['id']}")

    assert response.status_code == 204
    assert (await client.get(f"/sources/{source['id']}")).json()["collection_ids"] == []
    assert await _source_counts(client) == {"AI Podcasts": 0}


async def test_removing_a_source_not_in_the_collection_is_not_found(
    client: httpx.AsyncClient,
) -> None:
    collection_id = await _collection(client)
    source = (await _upload(client)).json()["source"]

    response = await client.delete(f"/collections/{collection_id}/sources/{source['id']}")

    assert response.status_code == 404


async def test_deleting_a_collection_keeps_its_sources(client: httpx.AsyncClient) -> None:
    collection_id = await _collection(client)
    source = (await _upload(client, collection_id=collection_id)).json()["source"]

    response = await client.delete(f"/collections/{collection_id}")

    assert response.status_code == 204
    assert (await client.get("/collections")).json() == []
    kept = await client.get(f"/sources/{source['id']}")
    assert kept.status_code == 200
    assert kept.json()["collection_ids"] == []


async def test_deleting_an_unknown_collection_is_not_found(client: httpx.AsyncClient) -> None:
    response = await client.delete(f"/collections/{UNKNOWN_ID}")

    assert response.status_code == 404


async def test_a_question_scoped_to_a_collection_cites_only_its_sources(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        ids = await _two_collections_with_the_same_talk(client, run_worker)
        courses, courses_source = ids["Courses"]

        body = (await _ask(client, courses)).json()

    assert body["found"] is True
    assert {c["source_id"] for c in body["citations"]} == {courses_source}
    # The other Collection's chunks never reached the LLM either.
    [(_, passages)] = generator.calls
    assert {p.source_title for p in passages} == {"Courses.mp3"}


async def test_an_unscoped_question_searches_every_collection(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        await _two_collections_with_the_same_talk(client, run_worker)

        body = (await _ask(client)).json()

    assert body["found"] is True
    [(_, passages)] = generator.calls
    assert {p.source_title for p in passages} == {"AI Podcasts.mp3", "Courses.mp3"}


async def test_a_question_scoped_to_an_empty_collection_is_not_found(
    settings: Settings, make_client: ClientFactory, run_worker: WorkerRunner
) -> None:
    generator = FakeGenerator()
    async with make_client(settings, generator=generator) as client:
        await _two_collections_with_the_same_talk(client, run_worker)
        empty = await _collection(client, "Empty")

        body = (await _ask(client, empty)).json()

    assert body["found"] is False
    assert body["citations"] == []
    assert generator.calls == []


async def test_a_question_scoped_to_an_unknown_collection_is_not_found(
    client: httpx.AsyncClient,
) -> None:
    response = await _ask(client, UNKNOWN_ID)

    assert response.status_code == 404
    assert response.json()["detail"] == "Collection not found."
