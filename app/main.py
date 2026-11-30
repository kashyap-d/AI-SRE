"""FastAPI entry point. Routes are added milestone by milestone."""

from fastapi import FastAPI

from app.settings import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    api = FastAPI(title="OnCall Copilot", version="0.1.0")

    @api.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness: the process is up."""
        return {"status": "ok"}

    @api.get("/readyz")
    async def readyz() -> dict[str, str]:
        """Readiness: dependencies are reachable. Checks are added as dependencies arrive."""
        return {"status": "ok", "mode": settings.app_mode}

    return api


app = create_app()
