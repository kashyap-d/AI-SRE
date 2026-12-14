"""Run manager: one background task per active incident.

Week 1 ships a **stub run** that emits the same kinds of events the real agent will, so the API,
event log, live stream and approvals can be built and tested now. In week 2 `StubAgent` is replaced
by the LangGraph agent; the RunManager and everything above it stay the same.
"""

import asyncio
import logging
from collections import defaultdict
from typing import Any, Protocol
from uuid import UUID

import asyncpg

from app import incidents
from app.events import EventLog
from app.models import Approval

log = logging.getLogger(__name__)


class Agent(Protocol):
    async def start(self, incident_id: UUID) -> None: ...
    async def resume(self, incident_id: UUID, approval: Approval) -> None: ...


class StubAgent:
    """Plays a fixed, realistic-looking investigation. Every event payload carries `stub: true`."""

    def __init__(self, pool: asyncpg.Pool, events: EventLog, step_delay: float = 0.4) -> None:
        self.pool, self.events, self.delay = pool, events, step_delay

    async def _emit(self, incident_id: UUID, type: str, node: str | None = None, **payload: Any) -> None:
        await self.events.append(incident_id, type, {"stub": True, **payload}, node=node)
        if self.delay:
            await asyncio.sleep(self.delay)

    async def _node(self, incident_id: UUID, node: str, **output: Any) -> None:
        await self._emit(incident_id, "node_started", node)
        await self._emit(incident_id, "node_finished", node, output=output)

    async def start(self, incident_id: UUID) -> None:
        inc = await incidents.get(self.pool, incident_id)
        assert inc is not None
        svc = inc.service
        await self._emit(incident_id, "run_started", agent="stub")
        await self._node(
            incident_id,
            "triage",
            service=svc,
            symptom="error rate above threshold",
            severity=inc.severity,
            is_noise=False,
        )
        await self._node(incident_id, "retrieve_context", hits=[{"source": f"runbooks/{svc}.md", "weak": False}])
        await self._emit(incident_id, "node_started", "investigate")
        await self._emit(
            incident_id,
            "tool_call",
            "investigate",
            tool="get_service_health",
            args={"service": svc},
            evidence_id="ev_1",
        )
        await self._emit(
            incident_id,
            "tool_result",
            "investigate",
            evidence_id="ev_1",
            tool="get_service_health",
            is_error=False,
            summary="error rate 27% vs 0.2%",
        )
        await self._emit(incident_id, "node_finished", "investigate", output={"evidence": ["ev_1"]})
        root_cause: dict[str, Any] = {
            "category": "bad_change",
            "service": svc,
            "summary": "stub hypothesis",
            "confidence": 0.8,
            "evidence_ids": ["ev_1"],
        }
        await self._node(incident_id, "hypothesize", **root_cause)
        proposal: dict[str, Any] = {
            "kind": "action",
            "tool": "rollback_change",
            "args": {"change_id": "chg_stub"},
            "risk": "low",
            "rationale": "stub",
            "expected_effect": "error rate back under 5%",
        }
        await self._node(incident_id, "propose_fix", **proposal)
        await incidents.update(self.pool, incident_id, root_cause=root_cause, proposal=proposal)

        approval_id = await incidents.ensure_pending_approval(
            self.pool, incident_id, proposal["tool"], proposal["args"], proposal["risk"]
        )
        # Event first, then status: anyone who sees `awaiting_approval` can also read the request.
        await self._emit(
            incident_id,
            "approval_request",
            "await_approval",
            approval_id=str(approval_id),
            tool=proposal["tool"],
            args=proposal["args"],
            risk=proposal["risk"],
            expected_effect=proposal["expected_effect"],
        )
        await incidents.update(self.pool, incident_id, status="awaiting_approval")

    async def resume(self, incident_id: UUID, approval: Approval) -> None:
        await self._emit(
            incident_id,
            "decision",
            "await_approval",
            approval_id=str(approval.id),
            status=approval.status,
            decided_by=approval.decided_by,
            reason=approval.reason,
        )
        if approval.status == "approved":
            await incidents.update(self.pool, incident_id, status="remediating")
            await self._node(incident_id, "execute", tool=approval.tool, args=approval.args, ok=True)
            await self._node(incident_id, "verify", healthy=True)
            await self._node(incident_id, "write_report", summary="stub report: fix applied and verified")
            await incidents.update(self.pool, incident_id, status="resolved")
            await self._emit(incident_id, "run_finished", outcome="resolved")
        else:
            await self._node(incident_id, "write_report", summary="stub report: fix rejected, handed to a human")
            await incidents.update(self.pool, incident_id, status="escalated")
            await self._emit(incident_id, "run_finished", outcome="escalated")


class RunManager:
    """Owns background tasks, so at most one step sequence runs per incident at a time."""

    def __init__(self, agent: Agent, events: EventLog) -> None:
        self.agent, self.events = agent, events
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        self._locks: defaultdict[UUID, asyncio.Lock] = defaultdict(asyncio.Lock)

    def is_running(self, incident_id: UUID) -> bool:
        task = self._tasks.get(incident_id)
        return task is not None and not task.done()

    def start(self, incident_id: UUID) -> None:
        if not self.is_running(incident_id):
            self._spawn(incident_id, self.agent.start(incident_id))

    def resume(self, incident_id: UUID, approval: Approval) -> None:
        self._spawn(incident_id, self.agent.resume(incident_id, approval))

    def _spawn(self, incident_id: UUID, coro: Any) -> None:
        async def guarded() -> None:
            async with self._locks[incident_id]:
                try:
                    await coro
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # a failed run must be visible, not silent
                    log.exception("run failed for incident %s", incident_id)
                    await self.events.append(incident_id, "run_failed", {"error": f"{type(exc).__name__}: {exc}"})

        self._tasks[incident_id] = asyncio.create_task(guarded(), name=f"run-{incident_id}")

    async def wait(self, incident_id: UUID) -> None:
        if task := self._tasks.get(incident_id):
            await task

    async def shutdown(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
