"""The API end to end: alert intake, dedupe, the stub run, approvals, the event stream and auth."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.db import create_pool
from app.events import Broker, EventLog
from app.main import create_app, sse_format
from app.settings import Settings

pytestmark = pytest.mark.db


def alert(fingerprint: str = "fp-checkout", status: str = "firing", **labels: str) -> dict[str, Any]:
    return {
        "status": status,
        "labels": {"alertname": "CheckoutErrorRateHigh", "service": "checkout", "severity": "sev2", **labels},
        "annotations": {"summary": "Checkout error rate above 5%"},
        "startsAt": datetime.now(UTC).isoformat(),
        "fingerprint": fingerprint,
    }


def webhook(*alerts: dict[str, Any]) -> dict[str, Any]:
    return {"version": "4", "status": alerts[0]["status"], "groupKey": "g", "alerts": list(alerts)}


async def eventually(check: Callable[[], Awaitable[bool]], seconds: float = 5.0) -> None:
    """Poll `check` until it is true; fail the test after `seconds`."""
    async with asyncio.timeout(seconds):
        while not await check():  # noqa: ASYNC110 - polling an HTTP API, not an in-process event
            await asyncio.sleep(0.02)


@pytest.fixture
async def app(db_url: str) -> AsyncIterator[FastAPI]:
    c = await asyncpg.connect(db_url)
    await c.execute("TRUNCATE incidents CASCADE")
    await c.close()
    api = create_app(Settings(database_url=SecretStr(db_url), _env_file=None), step_delay=0)
    async with api.router.lifespan_context(api):
        yield api


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def status_of(client: AsyncClient, incident_id: str) -> str:
    return str((await client.get(f"/incidents/{incident_id}")).json()["status"])


async def events_of(client: AsyncClient, incident_id: str, after: int = 0) -> list[dict[str, Any]]:
    r = await client.get(f"/incidents/{incident_id}/events", params={"follow": "false", "after": after})
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


async def open_incident(client: AsyncClient) -> tuple[str, dict[str, Any]]:
    """Post an alert and wait for the stub run to ask for approval."""
    r = await client.post("/webhooks/alertmanager", json=webhook(alert()))
    incident_id = r.json()[0]["incident_id"]

    async def waiting() -> bool:
        return await status_of(client, incident_id) == "awaiting_approval"

    await eventually(waiting)
    requests = [e for e in await events_of(client, incident_id) if e["type"] == "approval_request"]
    assert requests, "status says awaiting_approval, so the approval request must already be in the log"
    return incident_id, requests[0]


async def test_readyz_checks_the_database(client: AsyncClient) -> None:
    r = await client.get("/readyz")
    assert r.status_code == 200 and r.json()["status"] == "ok"


async def test_alert_creates_incident_and_repeat_attaches(client: AsyncClient) -> None:
    first = (await client.post("/webhooks/alertmanager", json=webhook(alert()))).json()[0]
    again = (await client.post("/webhooks/alertmanager", json=webhook(alert()))).json()[0]
    assert first["outcome"] == "created" and again["outcome"] == "repeated"
    assert first["incident_id"] == again["incident_id"]
    types = [e["type"] for e in await events_of(client, first["incident_id"])]
    assert types[0] == "incident_opened" and "alert_repeated" in types


async def test_concurrent_identical_alerts_open_one_incident(client: AsyncClient) -> None:
    posts = [client.post("/webhooks/alertmanager", json=webhook(alert("fp-race"))) for _ in range(8)]
    results = [r.json()[0] for r in await asyncio.gather(*posts)]
    assert len({r["incident_id"] for r in results}) == 1
    assert sum(r["outcome"] == "created" for r in results) == 1


async def test_invalid_payload_is_rejected(client: AsyncClient) -> None:
    r = await client.post("/webhooks/alertmanager", json={"status": "firing", "alerts": []})
    assert r.status_code == 422


async def test_stub_run_pauses_for_approval_then_resolves(client: AsyncClient) -> None:
    incident_id, request = await open_incident(client)
    assert request["payload"]["tool"] == "rollback_change"
    r = await client.post(
        f"/incidents/{incident_id}/approvals/{request['payload']['approval_id']}",
        json={"decision": "approve", "decided_by": "kashyap"},
    )
    assert r.status_code == 200 and r.json() == {"status": "approved"}

    async def resolved() -> bool:
        return await status_of(client, incident_id) == "resolved"

    await eventually(resolved)
    events = await events_of(client, incident_id)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1)), "sequence numbers must be gap-free"
    nodes = [e["node"] for e in events if e["type"] == "node_started"]
    assert nodes[-3:] == ["execute", "verify", "write_report"]
    assert events[-1]["type"] == "run_finished" and events[-1]["payload"]["outcome"] == "resolved"


async def test_rejection_needs_a_reason_and_escalates(client: AsyncClient) -> None:
    incident_id, request = await open_incident(client)
    url = f"/incidents/{incident_id}/approvals/{request['payload']['approval_id']}"
    assert (await client.post(url, json={"decision": "reject"})).status_code == 422
    assert (await client.post(url, json={"decision": "reject", "reason": "wrong service"})).status_code == 200

    async def escalated() -> bool:
        return await status_of(client, incident_id) == "escalated"

    await eventually(escalated)
    nodes = [e["node"] for e in await events_of(client, incident_id) if e["type"] == "node_started"]
    assert "execute" not in nodes, "a rejected action must never run"


async def test_first_decision_wins(client: AsyncClient) -> None:
    incident_id, request = await open_incident(client)
    url = f"/incidents/{incident_id}/approvals/{request['payload']['approval_id']}"
    first, second = await asyncio.gather(
        client.post(url, json={"decision": "approve"}),
        client.post(url, json={"decision": "reject", "reason": "no"}),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]


async def test_alert_resolving_while_waiting_expires_the_approval(client: AsyncClient) -> None:
    incident_id, request = await open_incident(client)
    await client.post("/webhooks/alertmanager", json=webhook(alert(status="resolved")))
    assert await status_of(client, incident_id) == "resolved"
    url = f"/incidents/{incident_id}/approvals/{request['payload']['approval_id']}"
    r = await client.post(url, json={"decision": "approve"})
    assert r.status_code == 409 and "expired" in r.json()["detail"]


async def test_replay_starts_after_last_event_id(client: AsyncClient) -> None:
    incident_id, _ = await open_incident(client)
    r = await client.get(
        f"/incidents/{incident_id}/events", params={"follow": "false"}, headers={"Last-Event-ID": "3"}
    )
    ids = [int(line[4:]) for line in r.text.splitlines() if line.startswith("id: ")]
    assert ids and ids[0] == 4
    assert r.headers["content-type"].startswith("text/event-stream")


async def test_live_subscribers_get_new_events(db_url: str) -> None:
    pool = await create_pool(db_url)
    try:
        await pool.execute("TRUNCATE incidents CASCADE")
        iid = await pool.fetchval(
            "INSERT INTO incidents (id, fingerprint, service, severity, status, alert) "
            "VALUES (gen_random_uuid(), 'fp-live', 'cart', 'sev3', 'investigating', '{}') "
            "RETURNING id"
        )
        broker = Broker()
        log = EventLog(pool, broker)
        q = broker.subscribe(iid)
        sent = await asyncio.gather(*(log.append(iid, "tick", {"n": i}) for i in range(20)))
        got = [q.get_nowait() for _ in range(20)]
        assert sorted(e.seq for e in sent) == list(range(1, 21)), (
            "concurrent appends get unique, gap-free seqs"
        )
        assert {e.seq for e in got} == set(range(1, 21))
        assert sse_format(got[0]).startswith(f"id: {got[0].seq}\n")
        broker.unsubscribe(iid, q)
        assert broker.subscriber_count(iid) == 0
    finally:
        await pool.close()


async def test_demo_token_required_when_configured(db_url: str) -> None:
    api = create_app(Settings(database_url=SecretStr(db_url), demo_token=SecretStr("s3cret"), _env_file=None))
    async with (
        api.router.lifespan_context(api),
        AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c,
    ):
        assert (await c.get("/incidents")).status_code == 401
        assert (await c.get("/incidents", headers={"Authorization": "Bearer wrong"})).status_code == 401
        assert (await c.get("/incidents", headers={"Authorization": "Bearer s3cret"})).status_code == 200
        assert (await c.get("/healthz")).status_code == 200, "health checks stay open"
