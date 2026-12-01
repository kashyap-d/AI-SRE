"""changes MCP server: read-only access to recent deploys and config changes.

"What changed recently?" is the first question in most incidents. Records never say which feature flag a
change maps to; that mapping lives in `lab.change_reverts`, which this server's database role cannot read.

Run: `uv run python -m mcp_servers.changes` (port 8102, path /mcp).
"""

from datetime import UTC, datetime
from typing import Literal, Protocol

import asyncpg
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from app.db import create_pool
from mcp_servers.common.core import FixtureStore, KnownService, ToolResult, parse_window
from mcp_servers.common.server import MCPSettings, add_lab_routes, new_server, serve

PORT = 8102
READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


class Change(BaseModel):
    id: str
    service: str
    kind: Literal["deploy", "config"]
    version: str | None = None
    summary: str
    actor: str
    at: datetime


class ChangeList(ToolResult):
    service: str | None
    since: str
    changes: list[Change] = Field(default_factory=list)  # newest first


class ChangeDetail(ToolResult):
    change: Change | None = None


class ChangesBackend(Protocol):
    async def list(self, service: str | None, since: datetime, limit: int) -> list[Change]: ...
    async def get(self, change_id: str) -> Change | None: ...
    @property
    def synthetic(self) -> bool: ...


class PostgresChanges:
    """Reads `changes.change_log`. In deployment it connects as a login user in the `mcp_changes` role."""

    synthetic = False

    def __init__(self, *, dsn: str | None = None, pool: asyncpg.Pool | None = None) -> None:
        self._dsn, self._pool = dsn, pool

    async def pool(self) -> asyncpg.Pool:
        """Created on first use, inside the server's own event loop."""
        if self._pool is None:
            self._pool = await create_pool(self._dsn, max_size=4)
        return self._pool

    async def list(self, service: str | None, since: datetime, limit: int) -> list[Change]:
        rows = await (await self.pool()).fetch(
            "SELECT id, service, kind, version, summary, actor, at FROM changes.change_log "
            "WHERE at >= $1 AND ($2::text IS NULL OR service = $2) ORDER BY at DESC LIMIT $3",
            since,
            service,
            limit,
        )
        return [Change(**dict(r)) for r in rows]

    async def get(self, change_id: str) -> Change | None:
        row = await (await self.pool()).fetchrow(
            "SELECT id, service, kind, version, summary, actor, at FROM changes.change_log WHERE id = $1",
            change_id,
        )
        return Change(**dict(row)) if row else None


class ReplayChanges:
    """Answers from `evals/fixtures/<scenario>/changes.json`."""

    def __init__(self, store: FixtureStore) -> None:
        self.store = store

    @property
    def synthetic(self) -> bool:
        return self.store.synthetic

    def _all(self) -> list[Change]:
        return [Change.model_validate(c) for c in self.store.section("changes") or []]

    async def list(self, service: str | None, since: datetime, limit: int) -> list[Change]:
        found = [c for c in self._all() if c.at >= since and (service is None or c.service == service)]
        return sorted(found, key=lambda c: c.at, reverse=True)[:limit]

    async def get(self, change_id: str) -> Change | None:
        return next((c for c in self._all() if c.id == change_id), None)


def build_server(
    backend: ChangesBackend, settings: MCPSettings, store: FixtureStore | None = None
) -> FastMCP:
    mcp = new_server(
        "changes",
        "Recent deploys and configuration changes per service. A change close in time to a symptom is a "
        "lead, not proof: check that the affected service and the evidence match.",
        settings,
        PORT,
    )

    @mcp.tool(annotations=READ_ONLY)
    async def list_changes(
        service: KnownService | None = None, since: str = "2h", limit: int = 20
    ) -> ChangeList:
        """Deploys and config changes in the last `since` (max 24h), newest first; optionally one service."""
        start = datetime.now(UTC) - parse_window(since)
        changes = await backend.list(service, start, max(1, min(limit, 100)))
        return ChangeList(service=service, since=since, changes=changes, synthetic=backend.synthetic)

    @mcp.tool(annotations=READ_ONLY)
    async def get_change(change_id: str) -> ChangeDetail:
        """Details of one change by id (for example `chg_0192`)."""
        change_id = change_id.strip()
        if not change_id or len(change_id) > 64:
            raise ToolError("change_id is required")
        change = await backend.get(change_id)
        return ChangeDetail(
            change=change,
            synthetic=backend.synthetic,
            note=None if change else f"no change with id {change_id!r}",
        )

    if store is not None:
        add_lab_routes(mcp, store)
    return mcp


def create_live(settings: MCPSettings) -> FastMCP:
    return build_server(PostgresChanges(dsn=settings.database_url.get_secret_value()), settings)


def create_replay(settings: MCPSettings) -> FastMCP:
    store = FixtureStore("changes", settings.fixtures_dir, settings.mcp_scenario)
    return build_server(ReplayChanges(store), settings, store)


def main() -> None:
    settings = MCPSettings()
    mcp = create_live(settings) if settings.mcp_backend == "live" else create_replay(settings)
    serve(mcp, settings)


if __name__ == "__main__":
    main()
