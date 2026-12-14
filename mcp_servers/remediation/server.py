"""remediation MCP server: the only component that can change the target system.

Two destructive tools. Each is refused unless a person approved *exactly this call*: the server reads the approval from
the database itself (approved, unexpired, never used, same tool, same argument hash), so the rule holds even if the
agent process were compromised. Approvals are single-use, and every attempt is audited, refused ones included.

Backends: "live" reverts feature flags through flagd-ui and restarts containers through a Docker socket proxy (to be
checked against the pinned OpenTelemetry Demo in the live phase); "replay" applies nothing and tells the replayed
telemetry server that the fix happened, so the fixtures' "after" state shows up for verification.

Run: `uv run python -m mcp_servers.remediation` (port 8103, path /mcp).
"""

import json
from typing import Any, Protocol, get_args
from uuid import UUID

import asyncpg
import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from app.db import create_pool
from app.incidents import stable_hash
from mcp_servers.common.core import KnownService
from mcp_servers.common.server import MCPSettings, new_server, serve

PORT = 8103
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
# Containers that may be restarted: the shop's application services, never infrastructure like Kafka or Postgres.
RESTARTABLE = frozenset(get_args(KnownService)) - {"kafka", "valkey-cart", "postgresql", "load-generator"}


class ActionResult(BaseModel):
    ok: bool
    detail: str
    replayed: bool = False


class Executor(Protocol):
    async def rollback(self, change_id: str, pool: asyncpg.Pool) -> str: ...
    async def restart(self, service: str) -> str: ...


# ── approval check ───────────────────────────────────────────────────────────
class Refused(Exception):
    pass


async def claim_approval(pool: asyncpg.Pool, approval_id: str, tool: str, args: dict[str, Any]) -> UUID:
    """Verify the approval and mark it used, atomically. Raises Refused with the reason."""
    try:
        aid = UUID(approval_id)
    except ValueError as exc:
        raise Refused("approval_id is not a valid id") from exc
    row = await pool.fetchrow("SELECT tool, args_hash, status, expires_at, used_at FROM approvals WHERE id = $1", aid)
    if row is None:
        raise Refused("no such approval")
    if row["status"] != "approved":
        raise Refused(f"approval is {row['status']}, not approved")
    if row["tool"] != tool or row["args_hash"] != stable_hash(args):
        raise Refused("approval does not match this exact call")
    if row["used_at"] is not None:
        raise Refused("approval was already used")
    # The used_at condition makes the claim atomic: two concurrent calls with one approval can't both pass.
    claimed = await pool.fetchval(
        "UPDATE approvals SET used_at = now() WHERE id = $1 AND used_at IS NULL AND expires_at > now() RETURNING id",
        aid,
    )
    if claimed is None:
        raise Refused("approval expired or was used concurrently")
    return aid


async def audit(
    pool: asyncpg.Pool, approval_id: str, tool: str, args: dict[str, Any], outcome: str, detail: str
) -> None:
    try:
        aid: UUID | None = UUID(approval_id)
    except ValueError:
        aid = None
    exists = aid is not None and await pool.fetchval("SELECT 1 FROM approvals WHERE id = $1", aid)
    await pool.execute(
        "INSERT INTO remediation_audit (approval_id, tool, args, outcome, detail) VALUES ($1, $2, $3, $4, $5)",
        aid if exists else None,
        tool,
        args,
        outcome,
        detail[:1000],
    )


# ── executors ────────────────────────────────────────────────────────────────
class ReplayExecutor:
    """Changes nothing; reports the action to the replayed telemetry server so its "after" state applies."""

    def __init__(self, telemetry_lab_url: str | None, http: httpx.AsyncClient | None = None) -> None:
        self.url, self.http = telemetry_lab_url, http

    async def _notify(self, action: str) -> str:
        if not self.url:
            return "replay: no telemetry server to notify"
        client = self.http or httpx.AsyncClient(timeout=10)
        try:
            r = await client.post(self.url, json={"action": action})
            r.raise_for_status()
            effect = r.json().get("has_effect")
        finally:
            if self.http is None:
                await client.aclose()
        outcome = "scenario has an after-state" if effect else "no after-state: nothing improves"
        return f"replay: {action} applied ({outcome})"

    async def rollback(self, change_id: str, pool: asyncpg.Pool) -> str:
        return await self._notify(f"rollback_change:{change_id}")

    async def restart(self, service: str) -> str:
        return await self._notify(f"restart_service:{service}")


class LiveExecutor:
    """Acts on the OpenTelemetry Demo. The change-to-flag mapping is in lab.change_reverts, which only this
    server's database role can read."""

    def __init__(self, flagd_ui_url: str, docker_proxy_url: str, http: httpx.AsyncClient | None = None) -> None:
        self.flagd, self.docker, self.http = flagd_ui_url.rstrip("/"), docker_proxy_url.rstrip("/"), http

    def _client(self) -> httpx.AsyncClient:
        return self.http or httpx.AsyncClient(timeout=15)

    async def rollback(self, change_id: str, pool: asyncpg.Pool) -> str:
        revert = await pool.fetchrow("SELECT flag, off_variant FROM lab.change_reverts WHERE change_id = $1", change_id)
        if revert is None:
            raise ToolError(f"no revert recorded for change {change_id!r}")
        client = self._client()
        try:
            current = (await client.get(f"{self.flagd}/api/read")).raise_for_status().json()
            flags = current.get("flags", current)
            if revert["flag"] not in flags:
                raise ToolError(f"flag {revert['flag']!r} not found in flagd")
            flags[revert["flag"]]["defaultVariant"] = revert["off_variant"]
            payload = {"data": json.dumps(current)}
            (await client.post(f"{self.flagd}/api/write", json=payload)).raise_for_status()
        finally:
            if self.http is None:
                await client.aclose()
        return f"rolled back {change_id}"

    async def restart(self, service: str) -> str:
        client = self._client()
        try:
            (await client.post(f"{self.docker}/containers/{service}/restart", params={"t": 10})).raise_for_status()
        finally:
            if self.http is None:
                await client.aclose()
        return f"restarted {service}"


# ── server ───────────────────────────────────────────────────────────────────
def build_server(
    pool_factory: Any, executor: Executor, settings: MCPSettings, *, replayed: bool, max_actions_per_hour: int = 3
) -> FastMCP:
    mcp = new_server(
        "remediation",
        "Changes the production system. Every call needs the approval_id of a person's approval for exactly that "
        "call; calls without one are refused and audited.",
        settings,
        PORT,
    )

    async def run(tool: str, args: dict[str, str], approval_id: str, action: Any) -> ActionResult:
        pool = await pool_factory()
        # Rate limit across all incidents, checked before the approval is claimed so a refusal doesn't use it up.
        recent = await pool.fetchval(
            "SELECT count(*) FROM remediation_audit WHERE outcome = 'applied' AND at > now() - interval '1 hour'"
        )
        if recent >= max_actions_per_hour:
            reason = f"rate limit: {recent} actions applied in the last hour (max {max_actions_per_hour})"
            await audit(pool, approval_id, tool, args, "refused", reason)
            raise ToolError(f"refused: {reason}")
        try:
            await claim_approval(pool, approval_id, tool, args)
        except Refused as exc:
            await audit(pool, approval_id, tool, args, "refused", str(exc))
            raise ToolError(f"refused: {exc}") from exc
        try:
            detail = await action(pool)
        except Exception as exc:
            await audit(pool, approval_id, tool, args, "failed", f"{type(exc).__name__}: {exc}")
            raise ToolError(f"failed: {exc}") from exc
        await audit(pool, approval_id, tool, args, "applied", detail)
        return ActionResult(ok=True, detail=detail, replayed=replayed)

    @mcp.tool(annotations=DESTRUCTIVE)
    async def rollback_change(change_id: str, approval_id: str) -> ActionResult:
        """Roll back a recent deploy or config change. Needs an approved approval_id for exactly this call."""
        return await run("rollback_change", {"change_id": change_id}, approval_id,
                         lambda pool: executor.rollback(change_id, pool))  # fmt: skip

    @mcp.tool(annotations=DESTRUCTIVE)
    async def restart_service(service: str, approval_id: str) -> ActionResult:
        """Restart a service's container: a short-term mitigation, not a fix. Needs an approved approval_id."""
        if service not in RESTARTABLE:
            raise ToolError(f"{service!r} may not be restarted")
        return await run("restart_service", {"service": service}, approval_id,
                         lambda pool: executor.restart(service))  # fmt: skip

    return mcp


class RemediationSettings(MCPSettings):
    telemetry_lab_url: str | None = "http://127.0.0.1:8101/_lab/applied"
    flagd_ui_url: str = "http://flagd-ui:4000/feature"
    docker_proxy_url: str = "http://docker-proxy:2375"
    max_actions_per_hour: int = 3


def create(settings: RemediationSettings | None = None) -> FastMCP:
    settings = settings or RemediationSettings()
    pool: list[asyncpg.Pool] = []

    async def pool_factory() -> asyncpg.Pool:  # created on first use, inside the server's event loop
        if not pool:
            pool.append(await create_pool(settings.database_url.get_secret_value(), max_size=4))
        return pool[0]

    live = settings.mcp_backend == "live"
    executor: Executor = (
        LiveExecutor(settings.flagd_ui_url, settings.docker_proxy_url)
        if live
        else ReplayExecutor(settings.telemetry_lab_url)
    )
    return build_server(
        pool_factory, executor, settings, replayed=not live, max_actions_per_hour=settings.max_actions_per_hour
    )


def main() -> None:
    settings = RemediationSettings()
    serve(create(settings), settings)


if __name__ == "__main__":
    main()
