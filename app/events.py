"""The append-only event log and the in-process broadcaster that feeds live SSE streams.

Every step of a run is written to Postgres first and only then pushed to subscribers, so a
client that reconnects (or the eval harness) always sees the complete history.
"""

import asyncio
import contextlib
from collections import defaultdict
from typing import Any
from uuid import UUID

import asyncpg

from app.models import Event


class Broker:
    """Fans new events out to live subscribers per incident. One process only (ADR d-in-process)."""

    def __init__(self, queue_size: int = 1000) -> None:
        self._subs: dict[UUID, set[asyncio.Queue[Event]]] = defaultdict(set)
        self._queue_size = queue_size

    def subscribe(self, incident_id: UUID) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(self._queue_size)
        self._subs[incident_id].add(q)
        return q

    def unsubscribe(self, incident_id: UUID, q: asyncio.Queue[Event]) -> None:
        self._subs[incident_id].discard(q)
        if not self._subs[incident_id]:
            del self._subs[incident_id]

    def publish(self, event: Event) -> None:
        for q in list(self._subs.get(event.incident_id, ())):
            # A stuck client must not block the run; it can catch up from the log on reconnect.
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(event)

    def subscriber_count(self, incident_id: UUID) -> int:
        return len(self._subs.get(incident_id, ()))


class EventLog:
    def __init__(self, pool: asyncpg.Pool, broker: Broker) -> None:
        self.pool = pool
        self.broker = broker

    async def append(
        self, incident_id: UUID, type: str, payload: dict[str, Any] | None = None, node: str | None = None
    ) -> Event:
        """Append one event with the next sequence number for this incident.

        A transaction-scoped advisory lock serialises appends per incident, so sequence numbers are
        gap-free and unique even with concurrent writers. It works through Supabase's transaction pooler.
        """
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1::text, 0))", str(incident_id)
            )
            row = await conn.fetchrow(
                "INSERT INTO incident_events (incident_id, seq, type, node, payload) "
                "SELECT $1, coalesce(max(seq), 0) + 1, $2, $3, $4 "
                "FROM incident_events WHERE incident_id = $1 "
                "RETURNING incident_id, seq, type, node, payload, created_at",
                incident_id,
                type,
                node,
                payload or {},
            )
        assert row is not None
        event = Event(**dict(row))
        self.broker.publish(event)
        return event

    async def list(self, incident_id: UUID, after: int = 0, limit: int = 10_000) -> list[Event]:
        rows = await self.pool.fetch(
            "SELECT incident_id, seq, type, node, payload, created_at FROM incident_events "
            "WHERE incident_id = $1 AND seq > $2 ORDER BY seq LIMIT $3",
            incident_id,
            after,
            limit,
        )
        return [Event(**dict(r)) for r in rows]
