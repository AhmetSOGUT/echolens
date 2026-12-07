from collections.abc import AsyncIterator

import httpx
import pytest

from echolens.api import create_app
from echolens.config import Settings


@pytest.fixture
def settings() -> Settings:
    """Settings for the real services from `docker compose up` (or CI service containers)."""
    return Settings()


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
