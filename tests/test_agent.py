"""The LangGraph agent with a scripted model and fake tools: routing, pause/resume, durability and safety rules.

These tests use the real graph, the real Postgres checkpointer, the event log and the approvals table. Only the model's
answers and the tool results are scripted, so every path is deterministic.
"""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pydantic import BaseModel

from agent.graph import Ctx, LangGraphAgent, build_graph
from agent.runtime import checkpointer
from app import incidents
from app.db import create_pool
from app.events import Broker, EventLog
from llm.gateway import LLMResult, LLMUnavailable, ToolCall

pytestmark = pytest.mark.db

CHANGES = {"changes": [{"id": "chg_0192", "service": "payment", "kind": "deploy", "summary": "Switch SDK"}]}
HEALTH = {"service": "checkout", "error_rate": 0.27, "error_rate_1h_ago": 0.002, "p95_ms": 412, "p95_ms_1h_ago": 380}
HEALTHY = HEALTH | {"error_rate": 0.003, "p95_ms": 390}


def res(text: str = "", calls: tuple[ToolCall, ...] = ()) -> LLMResult:
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
            for c in calls
        ]
    return LLMResult(text, "fast", "fake/model", False, 10, 5, 0.0, 1, tool_calls=calls, message=message)


class ScriptedLLM:
    """Plays back answers per agent step, like a model would."""

    def __init__(self, script: dict[str, list[Any]]) -> None:
        self.script, self.calls = {k: list(v) for k, v in script.items()}, []

    def _next(self, node: str) -> Any:
        self.calls.append(node)
        item = self.script[node].pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def complete(self, tier: str, messages: list[dict[str, Any]], *, node: str = "", **kw: Any) -> LLMResult:
        return self._next(node)  # type: ignore[no-any-return]

    async def complete_structured(
        self, tier: str, messages: list[dict[str, Any]], schema: type[BaseModel], *, node: str = "", **kw: Any
    ) -> tuple[BaseModel, list[LLMResult]]:
        return schema.model_validate(self._next(node)), [res()]

    def flush(self) -> None:
        pass


class FakeTools:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fixed = False  # set by FixingRemediator: health reads normal afterwards

    def specs(self) -> list[dict[str, Any]]:
        return [{"type": "function", "function": {"name": "get_service_health", "parameters": {}}}]

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        self.calls.append((name, args))
        if name == "list_changes":
            return json.dumps(CHANGES), False
        return json.dumps(HEALTHY if self.fixed else HEALTH), False


TRIAGE = {"service": "checkout", "symptom": "error rate 27%", "severity": "sev2", "is_noise": False}
ROOT = {"category": "bad_change", "service": "payment", "summary": "payment deploy broke charges",
        "evidence_ids": ["ev_1", "ev_2"], "confidence": 0.9}  # fmt: skip
ROLLBACK = {"kind": "action", "tool": "rollback_change", "args": {"change_id": "chg_0192"}, "rationale": "deploy",
            "expected_effect": "checkout errors below 1%", "risk": "low"}  # fmt: skip
REPORT = {"title": "Payment deploy", "summary": "s", "cause": "c", "evidence": ["ev_1"], "action": "a", "outcome": "o"}
TOOLS_THEN_DONE = [
    res(calls=(ToolCall("c1", "get_service_health", {"service": "checkout"}), ToolCall("c2", "list_changes", {}))),
    res("payment deploy chg_0192 three minutes before the errors (ev_1, ev_2)"),
]


def happy_script(**over: list[Any]) -> dict[str, list[Any]]:
    return {"triage": [TRIAGE], "investigate": list(TOOLS_THEN_DONE), "hypothesize": [ROOT],
            "propose_fix": [ROLLBACK], "write_report": [REPORT]} | over  # fmt: skip


@pytest.fixture
async def env(db_url: str) -> AsyncIterator[dict[str, Any]]:
    pool = await create_pool(db_url)
    await pool.execute("TRUNCATE incidents CASCADE")
    async with checkpointer(db_url) as saver:
        yield {"pool": pool, "saver": saver, "events": EventLog(pool, Broker())}
    await pool.close()


async def new_incident(pool: asyncpg.Pool) -> uuid.UUID:
    iid = uuid.uuid4()
    alert = {"labels": {"alertname": "CheckoutErrorRateHigh", "service": "checkout", "severity": "sev2"},
             "annotations": {}, "status": "firing", "fingerprint": str(iid)}  # fmt: skip
    await pool.execute(
        "INSERT INTO incidents (id, fingerprint, service, severity, status, alert) "
        "VALUES ($1, $2, 'checkout', 'sev2', 'investigating', $3)",
        iid, str(iid), alert,  # the app pool encodes dicts to JSON itself
    )  # fmt: skip
    return iid


def make_agent(
    env: dict[str, Any], llm: ScriptedLLM, tools: FakeTools | None = None, max_tools: int = 8, remediator: Any = None
) -> LangGraphAgent:
    ctx = Ctx(env["pool"], env["events"], llm, tools or FakeTools(), remediator or _Remediator(), max_tools,  # type: ignore[arg-type]
              index_reports=False, verify_attempts=2, verify_interval_s=0)  # fmt: skip
    return LangGraphAgent(build_graph(env["saver"]), ctx)


class _Remediator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], str]] = []

    async def execute(self, tool: str, args: dict[str, str], approval_id: str) -> dict[str, Any]:
        self.calls.append((tool, args, approval_id))
        return {"ok": True, "simulated": True}


async def event_types(pool: asyncpg.Pool, iid: uuid.UUID) -> list[str]:
    return [
        r["type"] for r in await pool.fetch("SELECT type FROM incident_events WHERE incident_id=$1 ORDER BY seq", iid)
    ]


async def approve(pool: asyncpg.Pool, iid: uuid.UUID, ok: bool = True) -> Any:
    approval_id = await pool.fetchval("SELECT id FROM approvals WHERE incident_id = $1 AND status='pending'", iid)
    return await incidents.decide(pool, iid, approval_id, ok, "kashyap", "" if ok else "wrong change")


# ── tests ────────────────────────────────────────────────────────────────────
async def test_investigates_pauses_for_approval_then_resumes_to_a_report(env: dict[str, Any]) -> None:
    pool, iid, tools = env["pool"], await new_incident(env["pool"]), FakeTools()
    agent = make_agent(env, ScriptedLLM(happy_script()), tools)
    await agent.start(iid)

    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "awaiting_approval"
    assert inc.root_cause and inc.root_cause["service"] == "payment"
    assert [n for n, _ in tools.calls] == ["get_service_health", "list_changes"]
    types = await event_types(pool, iid)
    assert types.index("approval_request") > types.index("tool_result")
    assert (await agent.graph.aget_state({"configurable": {"thread_id": str(iid)}})).next == ("await_approval",)

    approval = await approve(pool, iid)
    await agent.resume(iid, approval)
    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "resolved" and inc.report and inc.report["title"] == "Payment deploy"
    assert await pool.fetchval("SELECT count(*) FROM approvals WHERE incident_id=$1", iid) == 1, (
        "re-run made no new approval"
    )
    assert agent.ctx.remediator.calls == [("rollback_change", {"change_id": "chg_0192"}, str(approval.id))]  # type: ignore[attr-defined]
    assert (await event_types(pool, iid))[-1] == "run_finished"


async def test_approval_survives_a_restart(env: dict[str, Any]) -> None:
    pool, iid = env["pool"], await new_incident(env["pool"])
    llm = ScriptedLLM(happy_script())
    await make_agent(env, llm).start(iid)
    # A new agent and graph instance: the only thing shared is the checkpoint in Postgres.
    restarted = make_agent(env, llm)
    await restarted.start(iid)  # recovery on startup must not re-run a paused incident
    assert (await event_types(pool, iid)).count("run_started") == 1
    await restarted.resume(iid, await approve(pool, iid))
    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "resolved"


async def test_rejection_escalates_and_never_executes(env: dict[str, Any]) -> None:
    pool, iid = env["pool"], await new_incident(env["pool"])
    agent = make_agent(env, ScriptedLLM(happy_script()))
    await agent.start(iid)
    await agent.resume(iid, await approve(pool, iid, ok=False))
    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "escalated"
    assert agent.ctx.remediator.calls == []  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("change", "root"),
    [({"change_id": "chg_9999"}, ROOT), ({"change_id": "chg_0192"}, ROOT | {"confidence": 0.4})],
    ids=["unseen-change-id", "low-confidence"],
)
async def test_unsafe_proposals_become_escalations(
    env: dict[str, Any], change: dict[str, str], root: dict[str, Any]
) -> None:
    pool, iid = env["pool"], await new_incident(env["pool"])
    script = happy_script(hypothesize=[root], propose_fix=[ROLLBACK | {"args": change}])
    await make_agent(env, ScriptedLLM(script)).start(iid)
    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "escalated" and inc.proposal and inc.proposal["kind"] == "escalate"
    assert await pool.fetchval("SELECT count(*) FROM approvals WHERE incident_id=$1", iid) == 0
    assert "guardrail" in await event_types(pool, iid)


async def test_known_noise_skips_investigation(env: dict[str, Any]) -> None:
    pool, iid, tools = env["pool"], await new_incident(env["pool"]), FakeTools()
    await make_agent(
        env, ScriptedLLM({"triage": [TRIAGE | {"is_noise": True}], "write_report": [REPORT]}), tools
    ).start(iid)
    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "closed" and tools.calls == []

    iid, tools = await new_incident(env["pool"]), FakeTools()
    pool, iid, tools = env["pool"], await new_incident(env["pool"]), FakeTools()
    greedy = [res(calls=(ToolCall(f"c{i}a", "get_service_health", {}), ToolCall(f"c{i}b", "list_changes", {})))
              for i in range(3)]  # fmt: skip
    script = happy_script(investigate=[*greedy, res("done (ev_1, ev_2)")])
    await make_agent(env, ScriptedLLM(script), tools, max_tools=3).start(iid)
    assert len(tools.calls) == 3, "the fourth requested call is answered 'not run', never executed"


async def test_diagnosis_citing_unknown_evidence_is_capped(env: dict[str, Any]) -> None:
    pool, iid = env["pool"], await new_incident(env["pool"])
    script = happy_script(hypothesize=[ROOT | {"evidence_ids": ["ev_99"]}])
    await make_agent(env, ScriptedLLM(script)).start(iid)
    inc = await incidents.get(pool, iid)
    assert inc and inc.root_cause and inc.root_cause["confidence"] <= 0.3
    assert inc.proposal and inc.proposal["kind"] == "escalate", (
        "a diagnosis with no real evidence cannot lead to action"
    )


async def test_model_outage_escalates_with_the_reason(env: dict[str, Any]) -> None:
    pool, iid = env["pool"], await new_incident(env["pool"])
    script = happy_script(investigate=[LLMUnavailable("reasoning: ServiceUnavailableError: high demand")])
    await make_agent(env, ScriptedLLM(script)).start(iid)
    inc = await incidents.get(pool, iid)
    assert inc and inc.status == "escalated"
    assert (await event_types(pool, iid))[-1] == "run_failed"


class FixingRemediator(_Remediator):
    """Like the replayed remediation server: the action is applied and, if it's the right one, health recovers."""

    def __init__(self, tools: FakeTools, works: bool = True, ok: bool = True) -> None:
        super().__init__()
        self.tools, self.works, self.ok = tools, works, ok

    async def execute(self, tool: str, args: dict[str, str], approval_id: str) -> dict[str, Any]:
        self.calls.append((tool, args, approval_id))
        if not self.ok:
            return {"ok": False, "detail": "refused: approval does not match this exact call"}
        self.tools.fixed = self.works
        return {"ok": True, "replayed": True, "detail": f"replay: {tool} applied"}


async def finish(env: dict[str, Any], agent: LangGraphAgent) -> uuid.UUID:
    iid = await new_incident(env["pool"])
    await agent.start(iid)
    await agent.resume(iid, await approve(env["pool"], iid))
    return iid


async def test_verified_fix_resolves_the_incident(env: dict[str, Any]) -> None:
    tools = FakeTools()
    agent = make_agent(env, ScriptedLLM(happy_script()), tools, remediator=FixingRemediator(tools))
    iid = await finish(env, agent)
    inc = await incidents.get(env["pool"], iid)
    assert inc and inc.status == "resolved"
    last = await env["pool"].fetchval(
        "SELECT payload FROM incident_events WHERE incident_id=$1 ORDER BY seq DESC LIMIT 1", iid
    )
    assert last["outcome"] == "resolved_in_replay", "the report says the fix happened in replay, not production"


async def test_fix_that_does_not_work_triggers_one_reinvestigation_then_escalates(env: dict[str, Any]) -> None:
    tools = FakeTools()
    fixer = FixingRemediator(tools, works=False)
    script = happy_script(
        investigate=[*TOOLS_THEN_DONE, res("rollback did not help; still pointing at chg_0192 (ev_1)")],
        hypothesize=[ROOT, ROOT],
        propose_fix=[ROLLBACK, ROLLBACK],  # the model proposes the same failed fix again
    )
    iid = await finish(env, make_agent(env, ScriptedLLM(script), tools, remediator=fixer))
    inc = await incidents.get(env["pool"], iid)
    assert inc and inc.status == "escalated"
    assert inc.proposal and "already approved, executed and did not fix" in inc.proposal["rationale"]
    assert len(fixer.calls) == 1, "a failed fix is never retried automatically"


async def test_refused_action_escalates_without_verification(env: dict[str, Any]) -> None:
    tools = FakeTools()
    iid = await finish(
        env, make_agent(env, ScriptedLLM(happy_script()), tools, remediator=FixingRemediator(tools, ok=False))
    )
    inc = await incidents.get(env["pool"], iid)
    assert inc and inc.status == "escalated"
    health_checks = [c for c in tools.calls if c[0] == "get_service_health"]
    assert len(health_checks) == 1, "only the investigation's check; no verification of an action that didn't run"
