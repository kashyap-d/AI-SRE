"""Settings and plumbing shared by our MCP servers (transport security, lab control route, runner)."""

from pathlib import Path
from typing import Literal

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from mcp_servers.common.core import DEFAULT_FIXTURES, FixtureStore


class MCPSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", ".env.local"), env_file_encoding="utf-8", extra="ignore")

    # "replay" answers from fixtures (CI, development); "live" queries the real demo and database.
    mcp_backend: Literal["replay", "live"] = "replay"
    fixtures_dir: Path = DEFAULT_FIXTURES
    mcp_scenario: str | None = None  # replay scenario selected at startup (can be changed via /_lab/scenario)
    mcp_host: str = "127.0.0.1"
    # Host headers accepted (DNS-rebinding protection). Add container names when running in Docker.
    mcp_allowed_hosts: list[str] = ["localhost:*", "127.0.0.1:*"]
    database_url: SecretStr = SecretStr("postgresql://oncall:oncall@localhost:5432/oncall")


def new_server(name: str, instructions: str, settings: MCPSettings, port: int) -> FastMCP:
    return FastMCP(
        name,
        instructions=instructions,
        host=settings.mcp_host,
        port=port,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.mcp_allowed_hosts,
            allowed_origins=[f"http://{h}" for h in settings.mcp_allowed_hosts],
        ),
    )


def add_lab_routes(mcp: FastMCP, store: FixtureStore) -> None:
    """`GET/POST /_lab/scenario`: which replay scenario is active. Plain HTTP, not an MCP tool, so the
    agent can never see or call it; only the eval harness and the console's lab panel use it."""

    @mcp.custom_route("/_lab/scenario", methods=["GET", "POST"])  # type: ignore[untyped-decorator]
    async def scenario(request: Request) -> Response:
        if request.method == "POST":
            body = await request.json()
            try:
                store.set_scenario(str(body.get("scenario", "")))
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({"scenario": store.scenario, "available": store.scenarios()})

    @mcp.custom_route("/_lab/applied", methods=["POST"])  # type: ignore[untyped-decorator]
    async def applied(request: Request) -> Response:
        """Replay mode only: the remediation server reports an applied fix so replayed telemetry reflects it."""
        body = await request.json()
        try:
            changed = store.apply(str(body.get("action", "")))
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({"applied": store.applied, "has_effect": changed})


def serve(mcp: FastMCP, settings: MCPSettings) -> None:
    uvicorn.run(mcp.streamable_http_app(), host=settings.mcp_host, port=mcp.settings.port)
