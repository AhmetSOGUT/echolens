import httpx

from echolens.api import create_app
from echolens.config import Settings


async def test_api_is_ready_when_all_dependencies_are_reachable(client: httpx.AsyncClient) -> None:
    response = await client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "vector_store": "ok", "queue": "ok"},
    }


async def test_api_is_not_ready_and_names_the_unreachable_dependency(settings: Settings) -> None:
    unreachable = settings.model_copy(
        update={"redis_url": "redis://127.0.0.1:1/0", "dependency_timeout_seconds": 0.5}
    )
    transport = httpx.ASGITransport(app=create_app(unreachable))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["vector_store"] == "ok"
    assert body["checks"]["queue"].startswith("error")
