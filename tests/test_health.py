from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def test_healthz_and_readyz() -> None:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        live = await client.get("/healthz")
        ready = await client.get("/readyz")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json()["mode"] in {"lab", "prod"}
