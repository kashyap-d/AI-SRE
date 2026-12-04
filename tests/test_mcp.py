"""MCP servers: tool contracts, replay behaviour, guards, the Postgres change log, and a real HTTP client."""

import asyncio
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp import ClientSession
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from app.db import create_pool
from mcp_servers.changes.server import PostgresChanges, create_replay
from mcp_servers.changes.server import build_server as build_changes
from mcp_servers.common.core import FixtureStore, check_promql, parse_window, resolve_times
from mcp_servers.common.server import MCPSettings
from mcp_servers.telemetry.server import create as create_telemetry

TELEMETRY_TOOLS = {
    "get_service_health",
    "top_errors",
    "get_trace",
    "search_logs",
    "get_resource_usage",
    "query_metrics",
}


def settings(scenario: str | None = "payment-bad-deploy") -> MCPSettings:
    return MCPSettings(_env_file=None, mcp_scenario=scenario)  # type: ignore[call-arg]


# Sessions are opened inside each test: the MCP client runs in a task group that must be closed by the
# same task that opened it, which pytest fixture teardown doesn't guarantee.
def telemetry_session(scenario: str | None = "payment-bad-deploy") -> Any:
    return create_connected_server_and_client_session(create_telemetry(settings(scenario)))


def changes_session() -> Any:
    return create_connected_server_and_client_session(create_replay(settings()))


async def call(client: ClientSession, tool: str, **args: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, args)
    assert not result.isError, result.content
    assert result.structuredContent is not None
    return result.structuredContent


async def call_error(client: ClientSession, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args)
    assert result.isError, f"{tool} should have failed"
    return " ".join(getattr(c, "text", "") for c in result.content)


# ── telemetry ────────────────────────────────────────────────────────────────
async def test_telemetry_tools_are_read_only_with_typed_inputs() -> None:
    async with telemetry_session() as telemetry:
        tools = {t.name: t for t in (await telemetry.list_tools()).tools}
        assert set(tools) == TELEMETRY_TOOLS
        for tool in tools.values():
            assert tool.annotations and tool.annotations.readOnlyHint and not tool.annotations.destructiveHint
            assert tool.description and tool.outputSchema
        service_schema = tools["get_service_health"].inputSchema["properties"]["service"]
        assert "checkout" in service_schema["enum"] and "billing" not in service_schema["enum"]


async def test_health_shows_the_failing_service_and_baseline_for_others() -> None:
    async with telemetry_session() as telemetry:
        checkout = await call(telemetry, "get_service_health", service="checkout")
        assert checkout["error_rate"] == 0.27 and checkout["error_rate_1h_ago"] == 0.002
        assert checkout["synthetic"] is True and checkout["fixture_miss"] is False
        cart = await call(telemetry, "get_service_health", service="cart")  # unaffected: healthy baseline
        assert cart["error_rate"] < 0.01 and cart["fixture_miss"] is False


async def test_errors_lead_to_a_trace_that_names_the_failing_hop() -> None:
    async with telemetry_session() as telemetry:
        errors = await call(telemetry, "top_errors", service="payment")
        trace_id = errors["errors"][0]["sample_trace_ids"][0]
        trace = await call(telemetry, "get_trace", trace_id=trace_id)
        failing = [s for s in trace["spans"] if s["status"] == "error"]
        assert failing[-1]["service"] == "payment" and "invalid token" in failing[-1]["error"]


async def test_log_search_matches_words_level_and_recent_window() -> None:
    async with telemetry_session() as telemetry:
        found = await call(telemetry, "search_logs", service="payment", query="charge failed")
        assert len(found["groups"]) == 1 and found["groups"][0]["count"] == 128
        last_seen = datetime.fromisoformat(found["groups"][0]["last_seen"])
        assert datetime.now(UTC) - last_seen < timedelta(minutes=1), "relative fixture times resolve to now"
        assert (await call(telemetry, "search_logs", service="payment", query="nothing like this"))["groups"] == []
        info = await call(telemetry, "search_logs", service="payment", level="info")
        assert [g["template"] for g in info["groups"]] == ["card processor client initialised version=<*>"]


async def test_inputs_are_validated() -> None:
    async with telemetry_session() as telemetry:
        assert await call_error(telemetry, "get_service_health", service="billing")
        assert "invalid window" in await call_error(telemetry, "get_service_health", service="checkout", window="15x")
        assert await call_error(telemetry, "top_errors", service="checkout", window="48h")
        assert "not allowed" in await call_error(
            telemetry, "query_metrics", promql="node_cpu_seconds_total{mode='idle'}"
        )
        assert await call_error(telemetry, "query_metrics", promql="up", window="7h")


async def test_unrecorded_queries_are_marked_as_misses() -> None:
    async with telemetry_session() as telemetry:
        q = 'sum(rate(traces_span_metrics_calls_total{service_name="checkout"}[5m]))'
        result = await call(telemetry, "query_metrics", promql=q)
        assert result["fixture_miss"] is True and result["series"] == [] and result["note"]
        trace = await call(telemetry, "get_trace", trace_id="ffffffffffffffffffffffffffffffff")
        assert trace["fixture_miss"] is True


async def test_switching_scenarios() -> None:
    email = create_telemetry(settings("email-memory-leak"))
    async with create_connected_server_and_client_session(email) as client:
        usage = await call(client, "get_resource_usage", service="email")
    assert usage["memory_mb"] == 870 and usage["memory_mb_1h_ago"] == 190


async def test_no_scenario_selected_is_a_clear_error() -> None:
    async with create_connected_server_and_client_session(create_telemetry(settings(None))) as client:
        assert "no scenario selected" in await call_error(client, "get_service_health", service="checkout")


def test_guards_and_time_helpers() -> None:
    assert parse_window("15m") == timedelta(minutes=15)
    with pytest.raises(ToolError):
        parse_window("0m")
    assert check_promql('rate(traces_span_metrics_calls_total{service_name="a"}[5m])') == [
        "traces_span_metrics_calls_total"
    ]
    with pytest.raises(ToolError):
        check_promql("sum(rate(secret_metric[5m]))")
    anchor = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert resolve_times({"a": ["now-90s", "now", "x"]}, anchor) == {
        "a": ["2026-12-01T11:58:30+00:00", "2026-12-01T12:00:00+00:00", "x"]
    }
    with pytest.raises(ValueError, match="no telemetry fixtures"):
        FixtureStore("telemetry").set_scenario("does-not-exist")


# ── changes ──────────────────────────────────────────────────────────────────
async def test_change_log_newest_first_within_window() -> None:
    async with changes_session() as changes:
        tools = (await changes.list_tools()).tools
        assert {t.name for t in tools} == {"list_changes", "get_change"}
        assert all(t.annotations and t.annotations.readOnlyHint for t in tools)
        recent = await call(changes, "list_changes")
        assert [c["id"] for c in recent["changes"]] == ["chg_0192", "chg_0188"], "3-hour-old change is outside 2h"
        assert [c["id"] for c in (await call(changes, "list_changes", since="10m"))["changes"]] == ["chg_0192"]
        assert [c["id"] for c in (await call(changes, "list_changes", service="frontend"))["changes"]] == ["chg_0188"]
        detail = await call(changes, "get_change", change_id="chg_0192")
        assert detail["change"]["summary"].startswith("Switch card processor client")
        missing = await call(changes, "get_change", change_id="chg_nope")
        assert missing["change"] is None and "no change" in missing["note"]


@pytest.mark.db
async def test_postgres_change_log(db_url: str) -> None:
    pool = await create_pool(db_url)
    now = datetime.now(UTC)
    try:
        await pool.execute("DELETE FROM changes.change_log WHERE id LIKE 'chg_t%'")
        await pool.executemany(
            "INSERT INTO changes.change_log (id, service, kind, version, summary, actor, at) "
            "VALUES ($1, $2, 'deploy', '1.0', $3, 'ci-bot', $4)",
            [("chg_t1", "payment", "new client", now - timedelta(minutes=3)),
             ("chg_t2", "frontend", "layout", now - timedelta(minutes=30)),
             ("chg_t3", "cart", "old", now - timedelta(hours=5))],
        )  # fmt: skip
        server = build_changes(PostgresChanges(pool=pool), settings(None))
        async with create_connected_server_and_client_session(server) as client:
            listed = await call(client, "list_changes")
            assert listed["synthetic"] is False, "real database rows are not synthetic"
            ids = [c["id"] for c in listed["changes"] if c["id"].startswith("chg_t")]
            assert ids == ["chg_t1", "chg_t2"]
            only = (await call(client, "list_changes", service="payment"))["changes"]
            assert [c["id"] for c in only] == ["chg_t1"]
    finally:
        await pool.execute("DELETE FROM changes.change_log WHERE id LIKE 'chg_t%'")
        await pool.close()


# ── over real HTTP, through the client the agent will use ────────────────────
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def serve_in_background(mcp: FastMCP, port: int) -> tuple[uvicorn.Server, asyncio.Task[None]]:
    server = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(10):
        while not server.started:  # noqa: ASYNC110 - uvicorn exposes a flag, not an event
            await asyncio.sleep(0.02)
    return server, task


async def test_agent_client_over_streamable_http() -> None:
    port = free_port()
    server, task = await serve_in_background(create_telemetry(settings()), port)
    try:
        client = MultiServerMCPClient(
            {"telemetry": {"url": f"http://127.0.0.1:{port}/mcp", "transport": "streamable_http"}}
        )
        tools = {t.name: t for t in await client.get_tools()}
        assert set(tools) == TELEMETRY_TOOLS
        answer = await tools["get_service_health"].ainvoke({"service": "checkout"})
        assert "0.27" in str(answer)

        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            assert (await http.get("/_lab/scenario")).json()["scenario"] == "payment-bad-deploy"
            r = await http.post("/_lab/scenario", json={"scenario": "traffic-spike"})
            assert r.status_code == 200 and r.json()["scenario"] == "traffic-spike"
            assert (await http.post("/_lab/scenario", json={"scenario": "nope"})).status_code == 400
        answer = await tools["get_service_health"].ainvoke({"service": "frontend"})
        assert "160" in str(answer), "the running server now replays the traffic-spike scenario"
    finally:
        server.should_exit = True
        await task


async def test_unknown_host_header_is_rejected() -> None:
    """DNS-rebinding protection: only configured Host headers may talk to the server."""
    port = free_port()
    server, task = await serve_in_background(create_telemetry(settings()), port)
    try:
        async with httpx.AsyncClient() as http:
            r = await http.post(f"http://127.0.0.1:{port}/mcp", headers={"Host": "evil.example:80"}, json={})
        assert r.status_code in (400, 403, 421)
    finally:
        server.should_exit = True
        await task


async def test_agent_toolbox_offers_only_read_only_tools_over_http() -> None:
    """The agent's real toolbox against real servers: discovery, read-only filtering, compact results."""
    from agent.tools import MCPToolbox

    tel_port, chg_port = free_port(), free_port()
    tel, tel_task = await serve_in_background(create_telemetry(settings()), tel_port)
    chg, chg_task = await serve_in_background(create_replay(settings()), chg_port)
    try:
        box = await MCPToolbox(
            {"telemetry": f"http://127.0.0.1:{tel_port}/mcp", "changes": f"http://127.0.0.1:{chg_port}/mcp"}
        ).connect()
        names = {spec["function"]["name"] for spec in box.specs()}
        assert names == TELEMETRY_TOOLS | {"list_changes", "get_change"}
        text, is_error = await box.call("list_changes", {})
        assert not is_error and "chg_0192" in text and "\n  " not in text, "results are compact one-line JSON"
        text, is_error = await box.call("restart_service", {"service": "payment"})
        assert is_error and "not permitted" in text
    finally:
        for server in (tel, chg):
            server.should_exit = True
        await tel_task
        await chg_task
