from fastapi import FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware

from echolens.config import Settings
from echolens.readiness import check_dependencies


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="EchoLens", version="0.1.0")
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

    return app
