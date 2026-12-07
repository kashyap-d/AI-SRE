"""How the agent reaches the remediation server, and how it judges whether a fix worked.

The remediation tools are never in the investigation toolbox: only the `execute` step holds this connection, and it
only ever sends the call a person approved, with the approval id. The server re-checks that approval itself.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from agent.tools import compact


@dataclass
class MCPRemediator:
    url: str
    _tools: dict[str, BaseTool] = field(default_factory=dict)

    async def connect(self) -> "MCPRemediator":
        client = MultiServerMCPClient({"remediation": {"url": self.url, "transport": "streamable_http"}})
        self._tools = {t.name: t for t in await client.get_tools() if (t.metadata or {}).get("destructiveHint")}
        if set(self._tools) != {"rollback_change", "restart_service"}:
            raise RuntimeError(f"remediation server offers unexpected tools: {sorted(self._tools)}")
        return self

    async def execute(self, tool: str, args: dict[str, str], approval_id: str) -> dict[str, Any]:
        if tool not in self._tools:
            return {"ok": False, "detail": f"unknown action {tool!r}"}
        try:
            raw = compact(await self._tools[tool].ainvoke({**args, "approval_id": approval_id}))
        except Exception as exc:  # the server refused or failed; never retry an action automatically
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"[:500]}
        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            return {"ok": False, "detail": raw[:500]}  # refusals arrive as plain error text
        return result if isinstance(result, dict) else {"ok": False, "detail": raw[:500]}


def health_ok(h: dict[str, Any]) -> tuple[bool, str]:
    """Is a service back to normal? Compares with the same window an hour earlier (before the incident).

    Healthy when the error rate is at most max(1%, twice the earlier rate) and p95 latency is at most
    max(1.5 x earlier, earlier + 100 ms). Deterministic on purpose: verification must not depend on a model's opinion.
    """
    err, err0 = h.get("error_rate"), h.get("error_rate_1h_ago")
    p95, p950 = h.get("p95_ms"), h.get("p95_ms_1h_ago")
    if h.get("fixture_miss") or err is None:
        return False, "no health data"
    problems = []
    if err > max(0.01, 2 * (err0 or 0)):
        problems.append(f"error rate {err:.1%} (normal {err0 or 0:.1%})")
    if p95 is not None and p950 is not None and p95 > max(1.5 * p950, p950 + 100):
        problems.append(f"p95 {p95:.0f} ms (normal {p950:.0f} ms)")
    return (not problems), "; ".join(problems) or f"error rate {err:.1%}, p95 {p95} ms: normal"


def memory_ok(r: dict[str, Any]) -> tuple[bool, str]:
    mem, limit = r.get("memory_mb"), r.get("memory_limit_mb")
    if mem is None or not limit:
        return False, "no memory data"
    share = mem / limit
    return share < 0.7, f"memory {mem:.0f} of {limit:.0f} MB ({share:.0%})"
