"""FastAPI entry point: alert intake, incidents, the live event stream and approvals."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated
from uuid import UUID

import asyncpg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import incidents
from app.db import create_pool
from app.events import Broker, EventLog
from app.models import AMWebhook, DecisionIn, Event, Incident, WebhookResult
from app.runs import Agent, RunManager, StubAgent
from app.settings import Settings, get_settings

log = logging.getLogger(__name__)
KEEPALIVE_SECONDS = 15.0


def sse_format(event: Event) -> str:
    """One SSE message. `id` lets the browser resend Last-Event-ID on reconnect; `data` is the whole event."""
    return f"id: {event.seq}\nevent: message\ndata: {json.dumps(event.model_dump(mode='json'))}\n\n"


def create_app(settings: Settings | None = None, *, step_delay: float = 0.4) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncIterator[None]:
        pool = await create_pool(settings.database_url.get_secret_value())
        broker = Broker()
        events = EventLog(pool, broker)
        stack = AsyncExitStack()
        agent: Agent
        if settings.agent_mode == "langgraph":
            from agent.runtime import langgraph_agent  # imported lazily: heavy, and needs MCP servers running

            agent = await stack.enter_async_context(langgraph_agent(settings, pool, events))
        else:
            agent = StubAgent(pool, events, step_delay=step_delay)
        runs = RunManager(agent, events)
        api.state.pool, api.state.events, api.state.runs = pool, events, runs
        # Recovery: runs that were mid-investigation when the process stopped start again.
        # (The stub restarts from the top; the real agent will resume from its last checkpoint.)
        for row in await pool.fetch("SELECT id FROM incidents WHERE status = 'investigating'"):
            runs.start(row["id"])
        try:
            yield
        finally:
            await runs.shutdown()
            await stack.aclose()
            await pool.close()

    api = FastAPI(title="OnCall Copilot", version="0.1.0", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    def require_token(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        """When DEMO_TOKEN is set, every route except health checks needs `Authorization: Bearer <token>`."""
        if settings.demo_token is None:
            return
        if creds is None or creds.credentials != settings.demo_token.get_secret_value():
            raise HTTPException(401, "missing or wrong demo token")

    def pool_of(request: Request) -> asyncpg.Pool:
        return request.app.state.pool  # type: ignore[no-any-return]

    Auth = Depends(require_token)

    @api.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness: the process is up."""
        return {"status": "ok"}

    @api.get("/readyz")
    async def readyz(request: Request) -> dict[str, str]:
        """Readiness: Postgres answers. MCP servers are added to this check when they exist."""
        try:
            await pool_of(request).fetchval("SELECT 1")
        except (OSError, asyncpg.PostgresError) as exc:
            raise HTTPException(503, f"database unavailable: {type(exc).__name__}") from exc
        return {"status": "ok", "mode": settings.app_mode, "agent": settings.agent_mode}

    @api.post("/webhooks/alertmanager", dependencies=[Auth])
    async def alertmanager_webhook(body: AMWebhook, request: Request) -> list[WebhookResult]:
        """Turn each alert into an incident, or attach it to the open incident for the same alert."""
        pool, events, runs = pool_of(request), request.app.state.events, request.app.state.runs
        results: list[WebhookResult] = []
        for alert in body.alerts:
            if alert.status == "resolved":
                incident_id = await incidents.find_open(pool, alert.fingerprint)
                if incident_id is None:
                    continue
                await events.append(incident_id, "alert_resolved", {"alertname": alert.name})
                inc = await incidents.get(pool, incident_id)
                if inc and inc.status == "awaiting_approval":
                    # The problem went away while waiting for a person: nothing left to approve.
                    await incidents.expire_pending(pool, incident_id)
                    await incidents.update(pool, incident_id, status="resolved")
                    await events.append(incident_id, "run_finished", {"outcome": "self_recovered"})
                results.append(
                    WebhookResult(incident_id=incident_id, fingerprint=alert.fingerprint, outcome="resolved")
                )
                continue
            incident_id, created = await incidents.open_or_attach(pool, alert)
            if created:
                await events.append(incident_id, "incident_opened", {"alertname": alert.name, "labels": alert.labels})
                runs.start(incident_id)
            else:
                await events.append(incident_id, "alert_repeated", {"alertname": alert.name})
            results.append(
                WebhookResult(
                    incident_id=incident_id,
                    fingerprint=alert.fingerprint,
                    outcome="created" if created else "repeated",
                )
            )
        return results

    @api.get("/incidents", dependencies=[Auth])
    async def list_incidents(request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[Incident]:
        return await incidents.list_recent(pool_of(request), limit)

    @api.get("/incidents/{incident_id}", dependencies=[Auth])
    async def get_incident(incident_id: UUID, request: Request) -> Incident:
        inc = await incidents.get(pool_of(request), incident_id)
        if inc is None:
            raise HTTPException(404, "incident not found")
        return inc

    @api.get("/incidents/{incident_id}/events", dependencies=[Auth])
    async def incident_events(
        incident_id: UUID,
        request: Request,
        last_event_id: Annotated[int | None, Header()] = None,
        after: Annotated[int, Query(ge=0)] = 0,
        follow: bool = True,
    ) -> StreamingResponse:
        """Server-sent events: replay everything after `Last-Event-ID` (or `?after=`), then follow live.

        `?follow=false` returns the replay and closes, which is handy for scripts and evals.
        """
        if await incidents.get(pool_of(request), incident_id) is None:
            raise HTTPException(404, "incident not found")
        events: EventLog = request.app.state.events
        start_after = max(after, last_event_id or 0)

        async def stream() -> AsyncIterator[str]:
            # Subscribe before reading the replay, so nothing published in between is lost;
            # duplicates are dropped by sequence number.
            queue = events.broker.subscribe(incident_id) if follow else None
            last = start_after
            try:
                for ev in await events.list(incident_id, after=start_after):
                    yield sse_format(ev)
                    last = ev.seq
                while queue is not None:
                    try:
                        ev = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
                    except TimeoutError:
                        yield ": keep-alive\n\n"  # comment line: keeps proxies from closing an idle stream
                        continue
                    if ev.seq > last:
                        yield sse_format(ev)
                        last = ev.seq
            finally:
                if queue is not None:
                    events.broker.unsubscribe(incident_id, queue)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @api.post("/incidents/{incident_id}/approvals/{approval_id}", dependencies=[Auth])
    async def decide(incident_id: UUID, approval_id: UUID, body: DecisionIn, request: Request) -> dict[str, str]:
        """Approve or reject a proposed action. The first decision wins; later ones get 409."""
        pool = pool_of(request)
        if body.decision == "reject" and not body.reason.strip():
            raise HTTPException(422, "a reason is required to reject")
        approval = await incidents.decide(
            pool, incident_id, approval_id, body.decision == "approve", body.decided_by, body.reason
        )
        if approval is None:
            current = await incidents.get_approval(pool, approval_id)
            if current is None or current.incident_id != incident_id:
                raise HTTPException(404, "approval not found")
            state = "expired" if current.status == "pending" else current.status
            raise HTTPException(409, f"approval is already {state}")
        request.app.state.runs.resume(incident_id, approval)
        return {"status": approval.status}

    return api


app = create_app()
