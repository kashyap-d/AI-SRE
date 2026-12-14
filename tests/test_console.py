"""The web console's backend: lab scenario routes, the event-stream token, and static serving."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

import app.main as main
from app.main import create_app
from app.settings import Settings

pytestmark = pytest.mark.db


async def make(db_url: str, **overrides: Any) -> FastAPI:
    c = await asyncpg.connect(db_url)
    await c.execute("TRUNCATE incidents CASCADE")
    await c.close()
    return create_app(Settings(database_url=SecretStr(db_url), _env_file=None, **overrides), step_delay=0)


@pytest.fixture
async def client(db_url: str) -> AsyncIterator[AsyncClient]:
    api = await make(db_url)
    async with (
        api.router.lifespan_context(api),
        AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c,
    ):
        yield c


@pytest.fixture
def lab_servers(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Stand-ins for the replayed MCP servers' /_lab/scenario route. Records what the API sent."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"scenario": json.loads(request.content)["scenario"]})

    real = httpx.AsyncClient
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return seen


async def test_lists_scenarios_with_their_alerts(client: AsyncClient) -> None:
    scenarios = (await client.get("/lab/scenarios")).json()
    names = [s["name"] for s in scenarios]
    assert {"payment-bad-deploy", "email-memory-leak", "payment-deploy-injection"} <= set(names)
    for s in scenarios:
        assert s["alert"]["labels"]["service"], f"{s['name']} alert names no service"


async def test_starting_a_scenario_switches_fixtures_then_opens_an_incident(
    client: AsyncClient, lab_servers: list[httpx.Request]
) -> None:
    r = await client.post("/lab/scenarios/email-memory-leak/start")
    assert r.status_code == 200, r.text
    [result] = r.json()
    assert result["outcome"] == "created"
    # Both replayed servers were switched before the alert fired.
    assert sorted(req.url.path for req in lab_servers) == ["/_lab/scenario", "/_lab/scenario"]
    assert {req.url.port for req in lab_servers} == {8101, 8102}
    incident = (await client.get(f"/incidents/{result['incident_id']}")).json()
    assert incident["service"] == "email"
    assert incident["fingerprint"].startswith("lab-email-memory-leak-")

    again = (await client.post("/lab/scenarios/email-memory-leak/start")).json()[0]
    assert again["incident_id"] != result["incident_id"], "each start is a fresh incident"


@pytest.mark.parametrize("name", ["no-such-scenario", "%2e%2e", "Payment_Bad"])
async def test_unknown_or_odd_scenario_names_are_404(client: AsyncClient, name: str, lab_servers: list[Any]) -> None:
    assert (await client.post(f"/lab/scenarios/{name}/start")).status_code == 404
    assert lab_servers == [], "nothing is switched for a scenario that doesn't exist"


async def test_unreachable_fixture_server_is_a_502(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    real = httpx.AsyncClient
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(down), **kw))
    r = await client.post("/lab/scenarios/payment-bad-deploy/start")
    assert r.status_code == 502
    assert (await client.get("/incidents")).json() == [], "no incident opens if the fixtures couldn't be switched"


async def test_prod_mode_has_no_lab_routes(db_url: str) -> None:
    api = await make(db_url, app_mode="prod")
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c:
        assert (await c.get("/lab/scenarios")).status_code == 404


async def test_query_token_is_accepted_only_on_the_event_stream(db_url: str) -> None:
    api = await make(db_url, demo_token=SecretStr("s3cret"))
    auth = {"Authorization": "Bearer s3cret"}
    alert = json.loads((main.FIXTURES_DIR / "payment-bad-deploy" / "alert.json").read_text())
    alert |= {"startsAt": "2026-01-01T00:00:00Z", "fingerprint": "fp-token"}
    async with (
        api.router.lifespan_context(api),
        AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c,
    ):
        r = await c.post("/webhooks/alertmanager", json={"status": "firing", "alerts": [alert]}, headers=auth)
        iid = r.json()[0]["incident_id"]
        events = f"/incidents/{iid}/events"
        assert (await c.get(events, params={"follow": "false"})).status_code == 401
        assert (await c.get(events, params={"follow": "false", "token": "wrong"})).status_code == 401
        assert (await c.get(events, params={"follow": "false", "token": "s3cret"})).status_code == 200
        assert (await c.get("/incidents", params={"token": "s3cret"})).status_code == 401, "only the stream"
        assert (await c.get(f"/incidents/{iid}", params={"token": "s3cret"})).status_code == 401


async def test_console_is_served_without_shadowing_the_api(
    db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")
    monkeypatch.setattr(main, "CONSOLE_DIR", tmp_path)
    api = await make(db_url)
    async with (
        api.router.lifespan_context(api),
        AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c,
    ):
        page = await c.get("/")
        assert page.status_code == 200 and "id=root" in page.text
        assert (await c.get("/incidents")).headers["content-type"].startswith("application/json")
        assert (await c.get("/healthz")).json() == {"status": "ok"}


def test_blank_demo_token_means_auth_is_off() -> None:
    assert Settings(demo_token="", _env_file=None).demo_token is None
    assert Settings(demo_token="  ", _env_file=None).demo_token is None
    token = Settings(demo_token="s3cret", _env_file=None).demo_token
    assert token is not None and token.get_secret_value() == "s3cret"
