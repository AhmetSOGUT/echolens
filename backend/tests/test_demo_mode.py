"""The public demo: read-only mode, per-client rate limits and what the UI is told about the
deployment."""

import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.routing import APIRoute
from opentelemetry.trace import NoOpTracerProvider

from echolens.api import create_app
from echolens.config import Settings
from tests.conftest import ClientFactory
from tests.fakes import FakeEmbedder, FakeGenerator, FakeQueryRewriter, FakeYouTubeResolver

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
# Asking reads the archive; it is the one POST the demo serves.
ALLOWED_IN_READ_ONLY = {("POST", "/ask")}


def _app(settings: Settings) -> FastAPI:
    return create_app(
        settings,
        embedder=FakeEmbedder(),
        generators=[FakeGenerator()],
        youtube=FakeYouTubeResolver(),
        rewriters=[FakeQueryRewriter()],
        tracer_provider=NoOpTracerProvider(),
    )


@asynccontextmanager
async def _client(app: FastAPI, client_ip: str = "203.0.113.7") -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(client_ip, 50000))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


def _mutating_routes(app: FastAPI) -> list[tuple[str, str]]:
    """Every endpoint that isn't a read, with its path parameters filled in."""
    routes = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        path = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), route.path)
        routes += [(method, path) for method in sorted((route.methods or set()) - READ_METHODS)]
    return routes


async def test_read_only_mode_refuses_every_mutating_endpoint(settings: Settings) -> None:
    app = _app(settings.model_copy(update={"read_only": True}))
    refused = [r for r in _mutating_routes(app) if (r[0], r[1]) not in ALLOWED_IN_READ_ONLY]
    assert len(refused) >= 9  # uploads, YouTube, retry, deletion, Collections…

    async with _client(app) as client:
        for method, path in refused:
            response = await client.request(method, path, json={})
            assert response.status_code == 403, (method, path)
            assert "read-only" in response.json()["detail"]


async def test_read_only_mode_still_serves_reading_and_asking(
    settings: Settings, make_client: ClientFactory
) -> None:
    async with make_client(settings.model_copy(update={"read_only": True})) as client:
        assert (await client.get("/sources")).status_code == 200
        assert (await client.get("/collections")).status_code == 200
        response = await client.post("/ask", json={"question": "What is hybrid search?"})
        assert response.status_code == 200


async def test_without_read_only_mode_the_archive_can_be_changed(client: httpx.AsyncClient) -> None:
    response = await client.post("/collections", json={"name": "Talks"})

    assert response.status_code == 201


async def test_the_deployment_tells_the_ui_it_is_read_only_and_what_to_ask(
    settings: Settings, make_client: ClientFactory
) -> None:
    demo = settings.model_copy(
        update={
            "read_only": True,
            "example_questions": ["Hibrit arama neden önemli?", "What is a vector index?"],
        }
    )
    async with make_client(demo) as client:
        response = await client.get("/deployment")

    assert response.status_code == 200
    assert response.json() == {
        "read_only": True,
        "example_questions": ["Hibrit arama neden önemli?", "What is a vector index?"],
    }


async def test_a_self_hosted_deployment_is_writable_with_no_example_questions(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/deployment")

    assert response.json() == {"read_only": False, "example_questions": []}


async def test_too_many_questions_from_one_client_are_refused_clearly(
    settings: Settings,
) -> None:
    app = _app(settings.model_copy(update={"ask_rate_limit": 2}))
    question = {"question": "What is hybrid search?"}

    async with _client(app) as client:
        assert (await client.post("/ask", json=question)).status_code == 200
        assert (await client.post("/ask", json=question)).status_code == 200
        response = await client.post("/ask", json=question)

    assert response.status_code == 429
    assert "2 questions per minute" in response.json()["detail"]
    assert 0 < int(response.headers["Retry-After"]) <= 60


async def test_the_rate_limit_is_per_client(settings: Settings) -> None:
    app = _app(settings.model_copy(update={"ask_rate_limit": 1}))
    question = {"question": "What is hybrid search?"}

    async with _client(app, "203.0.113.1") as first, _client(app, "203.0.113.2") as second:
        assert (await first.post("/ask", json=question)).status_code == 200
        assert (await first.post("/ask", json=question)).status_code == 429
        assert (await second.post("/ask", json=question)).status_code == 200


async def test_behind_a_proxy_clients_are_told_apart_by_their_forwarded_address(
    settings: Settings,
) -> None:
    app = _app(settings.model_copy(update={"ask_rate_limit": 1, "trusted_proxies": 1}))
    question = {"question": "What is hybrid search?"}

    def from_visitor(ip: str) -> dict[str, str]:
        # A visitor may send their own X-Forwarded-For; the proxy appends the address it saw.
        return {"X-Forwarded-For": f"198.51.100.99, {ip}"}

    # Every request comes from the proxy's address.
    async with _client(app, "10.0.0.1") as proxy:
        first = await proxy.post("/ask", json=question, headers=from_visitor("203.0.113.1"))
        again = await proxy.post("/ask", json=question, headers=from_visitor("203.0.113.1"))
        other = await proxy.post("/ask", json=question, headers=from_visitor("203.0.113.2"))

    assert [first.status_code, again.status_code, other.status_code] == [200, 429, 200]


async def test_questions_are_unlimited_by_default(client: httpx.AsyncClient) -> None:
    for _ in range(5):
        response = await client.post("/ask", json={"question": "What is hybrid search?"})
        assert response.status_code == 200


async def test_the_ui_can_read_a_read_only_refusal_across_origins(settings: Settings) -> None:
    origin = settings.cors_origins[0]
    app = _app(settings.model_copy(update={"read_only": True}))

    async with _client(app) as client:
        response = await client.post("/collections", json={}, headers={"Origin": origin})

    assert response.status_code == 403
    assert response.headers["access-control-allow-origin"] == origin
