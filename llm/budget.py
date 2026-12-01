"""Spend limits: a per-incident budget and a daily cap across all incidents (USD).

Costs are stored on `incidents.cost_usd`, so limits survive restarts and the console can show spend per incident.
Calls not tied to an incident (eval judging, smoke tests) are not charged here; they are still traced.
"""

from uuid import UUID

import asyncpg


class BudgetExceeded(Exception):
    """Raised before a model call that the budget no longer allows. The agent turns it into an escalation."""


class Budget:
    def __init__(self, pool: asyncpg.Pool, per_incident_usd: float, daily_cap_usd: float) -> None:
        self.pool, self.per_incident, self.daily_cap = pool, per_incident_usd, daily_cap_usd

    async def check(self, incident_id: UUID | None) -> None:
        daily = await self.pool.fetchval(
            "SELECT coalesce(sum(cost_usd), 0)::float8 FROM incidents WHERE created_at >= date_trunc('day', now())"
        )
        if daily >= self.daily_cap:
            raise BudgetExceeded(f"daily spend cap reached (${daily:.2f} of ${self.daily_cap:.2f})")
        if incident_id is None:
            return
        spent = await self.pool.fetchval("SELECT cost_usd::float8 FROM incidents WHERE id = $1", incident_id)
        if spent is not None and spent >= self.per_incident:
            raise BudgetExceeded(f"incident budget used up (${spent:.4f} of ${self.per_incident:.2f})")

    async def charge(self, incident_id: UUID | None, cost_usd: float) -> None:
        if incident_id is not None and cost_usd > 0:
            await self.pool.execute(
                "UPDATE incidents SET cost_usd = cost_usd + $2, updated_at = now() WHERE id = $1",
                incident_id,
                cost_usd,
            )
