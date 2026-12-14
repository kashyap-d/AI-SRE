"""Spend limits: a per-incident budget and a daily cap across all incidents (USD), plus a cap on model calls and on
time per incident. The final report step is exempt from the per-incident caps, so a stopped run still gets documented.

Costs are stored on `incidents.cost_usd`, so limits survive restarts and the console can show spend per incident.
Calls not tied to an incident (eval judging, smoke tests) are not charged here; they are still traced.
"""

from uuid import UUID

import asyncpg


class BudgetExceeded(Exception):
    """Raised before a model call that the budget no longer allows. The agent turns it into an escalation."""


class Budget:
    EXEMPT_NODES = frozenset({"write_report"})

    def __init__(
        self,
        pool: asyncpg.Pool,
        per_incident_usd: float,
        daily_cap_usd: float,
        *,
        max_llm_calls: int = 20,
        max_minutes: float = 10.0,
    ) -> None:
        self.pool, self.per_incident, self.daily_cap = pool, per_incident_usd, daily_cap_usd
        self.max_llm_calls, self.max_minutes = max_llm_calls, max_minutes

    async def check(self, incident_id: UUID | None, node: str | None = None) -> None:
        daily = await self.pool.fetchval(
            "SELECT coalesce(sum(cost_usd), 0)::float8 FROM incidents WHERE created_at >= date_trunc('day', now())"
        )
        if daily >= self.daily_cap:
            raise BudgetExceeded(f"daily spend cap reached (${daily:.2f} of ${self.daily_cap:.2f})")
        if incident_id is None:
            return
        if node in self.EXEMPT_NODES:
            return
        row = await self.pool.fetchrow(
            "SELECT cost_usd::float8 AS spent, extract(epoch FROM now() - created_at) / 60 AS minutes, "
            "(SELECT count(*) FROM incident_events e WHERE e.incident_id = i.id AND e.type = 'llm_call') AS calls "
            "FROM incidents i WHERE id = $1",
            incident_id,
        )
        if row is None:
            return
        if row["spent"] >= self.per_incident:
            raise BudgetExceeded(f"incident budget used up (${row['spent']:.4f} of ${self.per_incident:.2f})")
        if row["calls"] >= self.max_llm_calls:
            raise BudgetExceeded(f"model call limit reached ({row['calls']} of {self.max_llm_calls})")
        if row["minutes"] >= self.max_minutes:
            raise BudgetExceeded(f"time limit reached ({row['minutes']:.1f} of {self.max_minutes:.0f} minutes)")

    async def charge(self, incident_id: UUID | None, cost_usd: float) -> None:
        if incident_id is not None and cost_usd > 0:
            await self.pool.execute(
                "UPDATE incidents SET cost_usd = cost_usd + $2, updated_at = now() WHERE id = $1",
                incident_id,
                cost_usd,
            )
