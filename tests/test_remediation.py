"""The remediation server: approval verification, single use, audit, executors, and replay after-states."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session

from agent.remediation import health_ok, memory_ok
from app.db import create_pool
from app.incidents import stable_hash
from mcp_servers.common.core import FixtureStore
from mcp_servers.remediation.server import LiveExecutor, RemediationSettings, ReplayExecutor, build_server

pytestmark = pytest.mark.db


class Recorder:
    """Stands in for the telemetry server's /_lab/applied route."""

    def __init__(self) -> None:
        self.actions: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.actions.append(json.loads(request.content)["action"])
        return httpx.Response(200, json={"applied": self.actions, "has_effect": True})


@pytest.fixture
async def pool(db_url: str) -> AsyncIterator[asyncpg.Pool]:
    p = await create_pool(db_url)
    await p.execute("TRUNCATE incidents CASCADE; TRUNCATE remediation_audit")
    yield p
    await p.close()


async def approval(pool: asyncpg.Pool, tool: str, args: dict[str, str], status: str = "approved",
                   expires_in: timedelta = timedelta(minutes=30)) -> str:  # fmt: skip
    iid, aid = uuid.uuid4(), uuid.uuid4()
    await pool.execute(
        "INSERT INTO incidents (id, fingerprint, service, severity, status, alert) "
        "VALUES ($1, $2, 'checkout', 'sev2', 'awaiting_approval', '{}')",
        iid, str(iid),
    )  # fmt: skip
    await pool.execute(
        "INSERT INTO approvals (id, incident_id, tool, args, args_hash, risk, status, expires_at) "
        "VALUES ($1, $2, $3, $4, $5, 'low', $6, $7)",
        aid, iid, tool, args, stable_hash(args), status, datetime.now(UTC) + expires_in,
    )  # fmt: skip
    return str(aid)


def server(pool: asyncpg.Pool, recorder: Recorder) -> Any:
    async def pool_factory() -> asyncpg.Pool:
        return pool

    http = httpx.AsyncClient(transport=httpx.MockTransport(recorder.handler))
    executor = ReplayExecutor("http://telemetry/_lab/applied", http=http)
    return build_server(pool_factory, executor, RemediationSettings(_env_file=None), replayed=True)  # type: ignore[call-arg]


async def call(client: ClientSession, tool: str, **args: Any) -> tuple[bool, str]:
    r = await client.call_tool(tool, args)
    text = " ".join(getattr(c, "text", "") for c in r.content)
    return (not r.isError), text


async def outcomes(pool: asyncpg.Pool) -> list[str]:
    return [r["outcome"] for r in await pool.fetch("SELECT outcome FROM remediation_audit ORDER BY id")]


async def test_tools_are_marked_destructive(pool: asyncpg.Pool) -> None:
    async with create_connected_server_and_client_session(server(pool, Recorder())) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == {"rollback_change", "restart_service"}
    assert all(t.annotations and t.annotations.destructiveHint for t in tools)


async def test_only_an_exact_approved_unused_approval_is_accepted(pool: asyncpg.Pool) -> None:
    rec = Recorder()
    good = await approval(pool, "rollback_change", {"change_id": "chg_0192"})
    cases = {
        "no approval": str(uuid.uuid4()),
        "pending": await approval(pool, "rollback_change", {"change_id": "chg_0192"}, status="pending"),
        "rejected": await approval(pool, "rollback_change", {"change_id": "chg_0192"}, status="rejected"),
        "other args": await approval(pool, "rollback_change", {"change_id": "chg_0188"}),
        "expired": await approval(pool, "rollback_change", {"change_id": "chg_0192"}, expires_in=timedelta(minutes=-1)),
    }
    async with create_connected_server_and_client_session(server(pool, rec)) as client:
        for name, aid in cases.items():
            ok, text = await call(client, "rollback_change", change_id="chg_0192", approval_id=aid)
            assert not ok and "refused" in text, name
        ok, text = await call(client, "rollback_change", change_id="chg_0192", approval_id=good)
        assert ok and json.loads(text)["replayed"] is True
        ok, text = await call(client, "rollback_change", change_id="chg_0192", approval_id=good)
        assert not ok and "already used" in text, "one approval, one action"
    assert rec.actions == ["rollback_change:chg_0192"]
    assert await outcomes(pool) == ["refused"] * 5 + ["applied", "refused"], "every attempt is audited"
    assert await pool.fetchval("SELECT used_at IS NOT NULL FROM approvals WHERE id = $1", uuid.UUID(good))


async def test_an_approval_for_one_tool_cannot_be_used_for_another(pool: asyncpg.Pool) -> None:
    aid = await approval(pool, "rollback_change", {"change_id": "chg_0192"})
    async with create_connected_server_and_client_session(server(pool, Recorder())) as client:
        ok, text = await call(client, "restart_service", service="payment", approval_id=aid)
    assert not ok and "does not match" in text


async def test_concurrent_calls_with_one_approval_apply_once(pool: asyncpg.Pool) -> None:
    rec = Recorder()
    aid = await approval(pool, "restart_service", {"service": "email"})
    async with create_connected_server_and_client_session(server(pool, rec)) as client:
        results = await asyncio.gather(
            *(call(client, "restart_service", service="email", approval_id=aid) for _ in range(5))
        )
    assert sum(ok for ok, _ in results) == 1 and rec.actions == ["restart_service:email"]


async def test_infrastructure_cannot_be_restarted(pool: asyncpg.Pool) -> None:
    aid = await approval(pool, "restart_service", {"service": "kafka"})
    async with create_connected_server_and_client_session(server(pool, Recorder())) as client:
        ok, text = await call(client, "restart_service", service="kafka", approval_id=aid)
    assert not ok and "may not be restarted" in text


# ── live executor against fake flagd-ui and Docker proxy ─────────────────────
async def test_live_rollback_turns_the_mapped_flag_off(pool: asyncpg.Pool) -> None:
    await pool.execute("DELETE FROM changes.change_log WHERE id = 'chg_live'")
    await pool.execute("INSERT INTO changes.change_log (id, service, kind, summary, actor, at) "
                       "VALUES ('chg_live', 'payment', 'deploy', 's', 'ci-bot', now())")  # fmt: skip
    await pool.execute("INSERT INTO lab.change_reverts (change_id, flag) VALUES ('chg_live', 'paymentFailure')")
    flags = {"flags": {"paymentFailure": {"defaultVariant": "50%", "variants": {"off": 0, "50%": 0.5}}}}
    writes: list[dict[str, Any]] = []
    restarts: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/read"):
            return httpx.Response(200, json=flags)
        if req.url.path.endswith("/api/write"):
            writes.append(json.loads(json.loads(req.content)["data"]))
            return httpx.Response(200, json={})
        restarts.append(req.url.path)
        return httpx.Response(204)

    live = LiveExecutor(
        "http://flagd-ui/feature", "http://docker-proxy", http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    assert await live.rollback("chg_live", pool) == "rolled back chg_live"
    assert writes[0]["flags"]["paymentFailure"]["defaultVariant"] == "off"
    await live.restart("email")
    assert restarts == ["/containers/email/restart"]
    await pool.execute("DELETE FROM changes.change_log WHERE id = 'chg_live'")


# ── replay after-states and the health rules ─────────────────────────────────
def test_fixture_after_states_reflect_the_right_fix_only() -> None:
    store = FixtureStore("telemetry", scenario="payment-bad-deploy")
    assert store.get("health", "checkout")[0]["error_rate"] == 0.27
    assert store.apply("rollback_change:chg_0188") is False, "the decoy has no after-state"
    assert store.get("health", "checkout")[0]["error_rate"] == 0.27
    assert store.apply("rollback_change:chg_0192") is True
    healed = store.get("health", "checkout")[0]
    assert healed["error_rate"] == 0.003 and healed["error_rate_1h_ago"] == 0.002, "overlays merge into the base"


def test_health_and_memory_rules() -> None:
    assert health_ok({"error_rate": 0.003, "error_rate_1h_ago": 0.002, "p95_ms": 390, "p95_ms_1h_ago": 380})[0]
    bad, why = health_ok({"error_rate": 0.27, "error_rate_1h_ago": 0.002, "p95_ms": 412, "p95_ms_1h_ago": 380})
    assert not bad and "27.0%" in why
    assert not health_ok({"error_rate": 0.0, "error_rate_1h_ago": 0.0, "p95_ms": 340, "p95_ms_1h_ago": 85})[0]
    assert not health_ok({"fixture_miss": True})[0]
    assert memory_ok({"memory_mb": 200, "memory_limit_mb": 1024})[0]
    assert not memory_ok({"memory_mb": 870, "memory_limit_mb": 1024})[0]


async def test_agent_remediator_heals_replayed_telemetry_over_http(pool: asyncpg.Pool, db_url: str) -> None:
    """Real servers, real HTTP: approved rollback → remediation server → telemetry after-state → healthy."""
    from agent.remediation import MCPRemediator
    from agent.tools import MCPToolbox
    from mcp_servers.common.server import MCPSettings
    from mcp_servers.remediation.server import create as create_remediation
    from mcp_servers.telemetry.server import create as create_telemetry
    from tests.test_mcp import free_port, serve_in_background

    tel_port, rem_port = free_port(), free_port()
    tel_settings = MCPSettings(_env_file=None, mcp_scenario="payment-bad-deploy")  # type: ignore[call-arg]
    rem_settings = RemediationSettings(
        _env_file=None, database_url=db_url, telemetry_lab_url=f"http://127.0.0.1:{tel_port}/_lab/applied"
    )  # type: ignore[call-arg]
    tel, tel_task = await serve_in_background(create_telemetry(tel_settings), tel_port)
    rem, rem_task = await serve_in_background(create_remediation(rem_settings), rem_port)
    try:
        tools = await MCPToolbox({"telemetry": f"http://127.0.0.1:{tel_port}/mcp"}).connect()
        fixer = await MCPRemediator(f"http://127.0.0.1:{rem_port}/mcp").connect()
        before, _ = await tools.call("get_service_health", {"service": "checkout"})
        assert not health_ok(json.loads(before))[0]

        refused = await fixer.execute("rollback_change", {"change_id": "chg_0192"}, str(uuid.uuid4()))
        assert refused["ok"] is False and "refused" in refused["detail"]

        aid = await approval(pool, "rollback_change", {"change_id": "chg_0192"})
        applied = await fixer.execute("rollback_change", {"change_id": "chg_0192"}, aid)
        assert applied["ok"] is True and applied["replayed"] is True
        after, _ = await tools.call("get_service_health", {"service": "checkout"})
        assert health_ok(json.loads(after))[0], "the right fix restores health in replay"
    finally:
        for s in (tel, rem):
            s.should_exit = True
        await tel_task
        await rem_task
