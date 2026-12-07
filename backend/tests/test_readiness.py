import httpx

from echolens.config import Settings
from tests.conftest import ClientFactory


async def test_api_is_ready_when_all_dependencies_are_reachable(client: httpx.AsyncClient) -> None:
    response = await client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "vector_store": "ok", "queue": "ok"},
    }


async def test_api_is_not_ready_and_names_the_unreachable_dependency(
    settings: Settings, make_client: ClientFactory
) -> None:
    unreachable = settings.model_copy(
        update={"redis_url": "redis://127.0.0.1:1/0", "dependency_timeout_seconds": 0.5}
    )
    async with make_client(unreachable) as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["vector_store"] == "ok"
    assert body["checks"]["queue"].startswith("error")
