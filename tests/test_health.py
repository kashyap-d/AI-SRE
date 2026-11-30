from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def test_healthz_needs_no_dependencies() -> None:
    """Liveness must answer even before the database pool exists (readiness is tested in test_api)."""
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        live = await client.get("/healthz")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
