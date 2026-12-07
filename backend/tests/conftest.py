import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import httpx
import pytest

from echolens.api import create_app
from echolens.config import Settings
from echolens.readiness import check_dependencies

ClientFactory = Callable[[Settings], AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture(scope="session", autouse=True)
def _services_are_running() -> None:
    """Fail fast with a clear message when the real services the API tests need are down."""
    checks = asyncio.run(check_dependencies(Settings()))
    down = [name for name, result in checks.items() if result != "ok"]
    if down:
        pytest.exit(
            f"Services not reachable: {', '.join(down)}. "
            "Start them with `docker compose up -d postgres qdrant redis`.",
            returncode=1,
        )


@pytest.fixture
def settings() -> Settings:
    """Settings for the real services from `docker compose up` (or CI service containers)."""
    return Settings()


@pytest.fixture
def make_client() -> ClientFactory:
    """Build an in-process HTTP client for an app created with the given settings."""

    @asynccontextmanager
    async def _make(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
        transport = httpx.ASGITransport(app=create_app(settings))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client

    return _make


@pytest.fixture
async def client(
    settings: Settings, make_client: ClientFactory
) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(settings) as c:
        yield c
