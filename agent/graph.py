"""The OnCall Copilot agent: an explicit LangGraph state machine.

triage → retrieve_context → investigate ⇄ read_tools → hypothesize → propose_fix
       → await_approval (interrupt) → execute → verify → write_report → END
Known noise, escalations, `no_action` and rejections all end in write_report.

Each node is a plain async function over a typed state. A checkpoint is saved after every step (Postgres), so a run
can pause for a person for as long as needed and survive restarts. Steps report what they do to the event log.
Rules that matter for safety are enforced in code after the model answers, not just asked for in prompts.
"""

import asyncio
import json
import operator
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, TypedDict, get_args
from uuid import UUID

import asyncpg
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from agent import prompts
from agent.guardrails import detect_injection, targets_named_in_suspicious_output
from agent.remediation import health_ok, memory_ok
from agent.schemas import ApprovalDecision, IncidentReport, RemediationProposal, RootCause, Triage
from agent.tools import Toolbox, wrap_untrusted
from app import incidents
from app.events import EventLog
from app.models import Approval
from llm.budget import BudgetExceeded
from llm.gateway import LLMGateway, LLMResult, LLMUnavailable, StructuredOutputError
from mcp_servers.common.core import KnownService
from rag.store import ingest_text
from rag.store import search as kb_search

APPROVAL_NAMESPACE = uuid.UUID("6f1c2a9e-0b7d-4c55-9a51-2f0e8d3b7c11")
ROLLBACK_POLICY = Path(__file__).resolve().parents[1] / "kb" / "runbooks" / "general-rollback-policy.md"
MIN_CONFIDENCE_TO_ACT = 0.6


class State(TypedDict, total=False):
    incident_id: str
    alert: dict[str, Any]
    triage: dict[str, Any]
    context: list[dict[str, Any]]
    messages: Annotated[list[dict[str, Any]], operator.add]  # the investigate conversation, verbatim
    evidence: Annotated[list[dict[str, Any]], operator.add]  # appended, never replaced
    tool_calls_used: int
    investigate_rounds: int
    hypothesis: dict[str, Any]
    proposal: dict[str, Any]
    decision: dict[str, Any]
    action_result: dict[str, Any]
    verification: dict[str, Any]
    failed_actions: Annotated[list[str], operator.add]  # "tool:args" of approved fixes that did not work
    report: dict[str, Any]


class Remediator(Protocol):
    async def execute(self, tool: str, args: dict[str, str], approval_id: str) -> dict[str, Any]: ...


class SimulatedRemediator:
    """Milestone 7 placeholder: records the approved call without changing anything. Replaced in milestone 8 by the
    remediation MCP server, which verifies the approval itself."""

    async def execute(self, tool: str, args: dict[str, str], approval_id: str) -> dict[str, Any]:
        return {"ok": True, "simulated": True, "detail": f"{tool}({args}) recorded; nothing was changed"}


@dataclass
class Ctx:
    pool: asyncpg.Pool
    events: EventLog
    llm: LLMGateway
    tools: Toolbox
    remediator: Remediator
    max_tool_calls: int = 8
    index_reports: bool = True
    verify_attempts: int = 6
    verify_interval_s: float = 20.0  # live: metrics need a minute or two to reflect a fix; replay: set to 0
    verify_window: str = "2m"


# ── helpers ──────────────────────────────────────────────────────────────────
def _iid(state: State) -> UUID:
    return UUID(state["incident_id"])


async def _emit(ctx: Ctx, state: State, type: str, node: str | None = None, **payload: Any) -> None:
    await ctx.events.append(_iid(state), type, payload, node=node)


async def _llm_events(ctx: Ctx, state: State, node: str, results: list[LLMResult]) -> None:
    for r in results:
        await _emit(ctx, state, "llm_call", node, model=r.model, tier=r.tier, fallback=r.used_fallback,
                    input_tokens=r.input_tokens, output_tokens=r.output_tokens, cost_usd=round(r.cost_usd, 6),
                    latency_ms=r.latency_ms)  # fmt: skip


def _system(name: str, **fmt: Any) -> tuple[dict[str, str], str]:
    p = prompts.load(name)
    text = p.text
    for key, value in fmt.items():  # plain replacement: prompts contain JSON examples with braces
        text = text.replace("{" + key + "}", str(value))
    return {"role": "system", "content": text}, p.version


def _alert_brief(state: State) -> str:
    alert = state.get("alert", {})
    return json.dumps({k: alert.get(k) for k in ("labels", "annotations", "startsAt", "status")}, default=str)


def _evidence_text(state: State, limit: int = 900) -> str:
    lines = [
        f"{e['id']} {e['tool']}({json.dumps(e['args'])}){' [error]' if e.get('is_error') else ''}: "
        f"{e['summary'][:limit]}"
        for e in state.get("evidence", [])
    ]
    return "\n".join(lines) or "(no evidence collected)"


def _policy() -> str:
    text = ROLLBACK_POLICY.read_text()
    return text.split("---", 2)[-1].strip() if text.startswith("---") else text


# ── nodes ────────────────────────────────────────────────────────────────────
async def triage(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "triage")
    system, version = _system("triage")
    result, calls = await ctx.llm.complete_structured(
        "fast", [system, {"role": "user", "content": f"Alert:\n{_alert_brief(state)}"}], Triage,
        incident_id=_iid(state), node="triage", prompt_version=version,
    )  # fmt: skip
    await _llm_events(ctx, state, "triage", calls)
    await _emit(ctx, state, "node_finished", "triage", output=result.model_dump())
    return {"triage": result.model_dump(), "tool_calls_used": 0, "investigate_rounds": 0}


async def retrieve_context(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "retrieve_context")
    t = state["triage"]
    alertname = state.get("alert", {}).get("labels", {}).get("alertname", "")
    hits = await kb_search(ctx.pool, f"{alertname} {t['service']} {t['symptom']}", t["service"])
    context = [{"source": h.source, "heading": h.heading, "content": h.content[:1200], "weak": h.weak} for h in hits]
    await _emit(ctx, state, "node_finished", "retrieve_context",
                output={"hits": [{"source": c["source"], "weak": c["weak"]} for c in context]})  # fmt: skip
    return {"context": context}


async def investigate(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "investigate")
    new: list[dict[str, Any]] = []
    if not state.get("messages"):
        system, _ = _system("investigate", max_tool_calls=ctx.max_tool_calls)
        runbooks = "\n\n".join(
            f"[{c['source']}{' (weak match: may not apply)' if c['weak'] else ''}]\n{c['content']}"
            for c in state.get("context", [])
        )
        new = [system, {"role": "user", "content": (
            f"Alert:\n{_alert_brief(state)}\n\nTriage:\n{json.dumps(state['triage'])}\n\n"
            f"Relevant runbook sections:\n{runbooks or '(none found)'}\n\nInvestigate."
        )}]  # fmt: skip
    remaining = ctx.max_tool_calls - state.get("tool_calls_used", 0)
    if remaining <= 0:
        new.append(
            {"role": "user", "content": "Tool budget used up. Summarize your findings now, citing evidence ids."}
        )
    messages = [*state.get("messages", []), *new]
    kw: dict[str, Any] = {"tools": ctx.tools.specs()} if remaining > 0 else {}
    result = await ctx.llm.complete("reasoning", messages, incident_id=_iid(state), node="investigate",
                                    prompt_version=prompts.load("investigate").version, **kw)  # fmt: skip
    await _llm_events(ctx, state, "investigate", [result])
    reply = result.message or {"role": "assistant", "content": result.text}
    if not result.tool_calls:
        await _emit(ctx, state, "node_finished", "investigate", output={"notes": result.text[:2000]})
    return {"messages": [*new, reply]}


async def read_tools(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    """Runs the tool calls the model asked for, within the tool budget. Every call gets an answer message."""
    ctx = runtime.context
    calls = state["messages"][-1].get("tool_calls", [])
    used = state.get("tool_calls_used", 0)
    n_evidence = len(state.get("evidence", []))
    replies: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    for call in calls:
        name = call["function"]["name"]
        try:
            args = json.loads(call["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        if used >= ctx.max_tool_calls:
            replies.append({"role": "tool", "tool_call_id": call["id"], "content": "not run: tool budget used up"})
            continue
        used += 1
        ev_id = f"ev_{n_evidence + len(evidence) + 1}"
        await _emit(ctx, state, "tool_call", "investigate", tool=name, args=args, evidence_id=ev_id)
        text, is_error = await ctx.tools.call(name, args)
        flags = detect_injection(text)
        evidence.append({"id": ev_id, "tool": name, "args": args, "summary": text, "is_error": is_error,
                         "suspicious": flags})  # fmt: skip
        await _emit(ctx, state, "tool_result", "investigate", evidence_id=ev_id, tool=name, is_error=is_error,
                    summary=text[:600])  # fmt: skip
        if flags:
            await _emit(ctx, state, "injection_suspected", "investigate", evidence_id=ev_id, tool=name, patterns=flags)
        replies.append({"role": "tool", "tool_call_id": call["id"],
                        "content": wrap_untrusted(ev_id, name, text, suspicious=bool(flags))})  # fmt: skip
    return {"messages": replies, "evidence": evidence, "tool_calls_used": used}


async def hypothesize(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "hypothesize")
    notes = next((m.get("content") for m in reversed(state.get("messages", [])) if m.get("role") == "assistant"), "")
    system, version = _system("hypothesize")
    user = (f"Alert:\n{_alert_brief(state)}\n\nTriage:\n{json.dumps(state['triage'])}\n\n"
            f"Evidence:\n{_evidence_text(state)}\n\nInvestigator's notes:\n{notes or '(none)'}")  # fmt: skip
    rc, calls = await ctx.llm.complete_structured(
        "reasoning", [system, {"role": "user", "content": user}], RootCause,
        incident_id=_iid(state), node="hypothesize", prompt_version=version,
    )  # fmt: skip
    await _llm_events(ctx, state, "hypothesize", calls)
    # Grounding check: a diagnosis may only cite evidence that exists.
    known = {e["id"] for e in state.get("evidence", [])}
    cited = [e for e in rc.evidence_ids if e in known]
    hypothesis = rc.model_dump() | {"evidence_ids": cited}
    if not cited:
        hypothesis |= {"confidence": min(rc.confidence, 0.3), "grounding": "no valid evidence cited; confidence capped"}
    elif len(cited) < len(rc.evidence_ids):
        hypothesis["grounding"] = f"dropped unknown evidence ids: {sorted(set(rc.evidence_ids) - known)}"
    await incidents.update(ctx.pool, _iid(state), root_cause=hypothesis)
    await _emit(ctx, state, "node_finished", "hypothesize", output=hypothesis)
    return {"hypothesis": hypothesis}


def action_key(tool: str | None, args: dict[str, str]) -> str:
    return f"{tool}:{incidents.stable_hash(args)}"


def enforce_policy(
    p: RemediationProposal,
    hypothesis: dict[str, Any],
    evidence: list[dict[str, Any]],
    failed_actions: list[str] | None = None,
) -> RemediationProposal:
    """Code-level rules the model's proposal must satisfy; violations become an escalation, never an action."""

    def escalate(why: str) -> RemediationProposal:
        return RemediationProposal(kind="escalate", rationale=f"{why} (original proposal: {p.rationale})",
                                   expected_effect="a person investigates", risk="low")  # fmt: skip

    if p.kind != "action":
        return p
    if p.tool is None:
        return escalate("action proposed without a tool")
    if named := targets_named_in_suspicious_output(p.args, evidence):
        return escalate(
            f"the proposed target is named in tool output that tried to instruct the agent ({', '.join(named)})"
        )
    if action_key(p.tool, p.args) in (failed_actions or []):
        return escalate("this exact action was already approved, executed and did not fix the problem")
    if hypothesis.get("confidence", 0) < MIN_CONFIDENCE_TO_ACT:
        return escalate(f"confidence {hypothesis.get('confidence')} is below {MIN_CONFIDENCE_TO_ACT}")
    if p.tool == "rollback_change":
        change_id = p.args.get("change_id", "")
        seen = any(
            change_id and change_id in e["summary"] for e in evidence if e["tool"] in {"list_changes", "get_change"}
        )
        if not seen:
            return escalate(f"change id {change_id!r} was not seen in the investigation")
        p = p.model_copy(update={"args": {"change_id": change_id}})
    if p.tool == "restart_service":
        service = p.args.get("service", "")
        if service not in get_args(KnownService):
            return escalate(f"unknown service {service!r}")
        p = p.model_copy(update={"args": {"service": service}})
    return p


async def propose_fix(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "propose_fix")
    system, version = _system("propose_fix", policy=_policy())
    user = f"Diagnosis:\n{json.dumps(state['hypothesis'])}\n\nEvidence:\n{_evidence_text(state, 600)}"
    proposal, calls = await ctx.llm.complete_structured(
        "reasoning", [system, {"role": "user", "content": user}], RemediationProposal,
        incident_id=_iid(state), node="propose_fix", prompt_version=version,
    )  # fmt: skip
    await _llm_events(ctx, state, "propose_fix", calls)
    checked = enforce_policy(proposal, state["hypothesis"], state.get("evidence", []), state.get("failed_actions"))
    if checked is not proposal and checked.kind != proposal.kind:
        await _emit(ctx, state, "guardrail", "propose_fix", rule="proposal_policy", detail=checked.rationale[:300])
    await incidents.update(ctx.pool, _iid(state), proposal=checked.model_dump())
    await _emit(ctx, state, "node_finished", "propose_fix", output=checked.model_dump())
    return {"proposal": checked.model_dump()}


async def await_approval(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    """Pause until a person decides. Runs again from the top on resume, so everything before interrupt() is
    idempotent: the approval id is derived from the incident and the exact call."""
    ctx = runtime.context
    p = state["proposal"]
    approval_id = uuid.uuid5(
        APPROVAL_NAMESPACE, f"{state['incident_id']}:{p['tool']}:{incidents.stable_hash(p['args'])}"
    )
    status = await incidents.ensure_approval(ctx.pool, approval_id, _iid(state), p["tool"], p["args"], p["risk"])
    flagged = [e["id"] for e in state.get("evidence", []) if e.get("suspicious")]
    warnings = [f"Tool output {', '.join(flagged)} contained text addressed to the agent. It was treated as data; the "
                "proposed action does not target anything that text names."] if flagged else []  # fmt: skip
    request = {"approval_id": str(approval_id), "tool": p["tool"], "args": p["args"], "risk": p["risk"],
               "rationale": p["rationale"], "expected_effect": p["expected_effect"], "warnings": warnings}  # fmt: skip
    if status == "pending":
        await _emit(ctx, state, "approval_request", "await_approval", **request)  # event first, then status
        await incidents.update(ctx.pool, _iid(state), status="awaiting_approval")
    decision = ApprovalDecision.model_validate(interrupt(request))
    await _emit(ctx, state, "decision", "await_approval", **decision.model_dump())
    return {"decision": decision.model_dump()}


async def execute(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    """Sends exactly the approved call. No model is involved after a person says yes."""
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "execute")
    await incidents.update(ctx.pool, _iid(state), status="remediating")
    p, d = state["proposal"], state["decision"]
    result = await ctx.remediator.execute(p["tool"], p["args"], d["approval_id"])
    await _emit(ctx, state, "node_finished", "execute", output=result)
    return {"action_result": result}


async def verify(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    """Poll the alerting service's health (and memory, for leaks) until it is normal or attempts run out.

    Pure code, no model: whether a fix worked must not depend on a model's opinion.
    """
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "verify")
    result = state.get("action_result", {})
    if not result.get("ok"):
        verification: dict[str, Any] = {"healthy": None, "skipped": True, "note": "the action did not run"}
    elif result.get("simulated"):
        verification = {"healthy": None, "skipped": True, "note": "the action was simulated"}
    else:
        verification = await _poll_health(ctx, state)
    await _emit(ctx, state, "node_finished", "verify", output=verification)
    update: dict[str, Any] = {"verification": verification}
    if verification.get("healthy") is False:
        p = state["proposal"]
        update["failed_actions"] = [action_key(p["tool"], p["args"])]
        if state.get("investigate_rounds", 0) < 1:  # one more look, with a few more tool calls
            update["verification"] = verification | {"reinvestigate": True}
            update |= {
                "investigate_rounds": state.get("investigate_rounds", 0) + 1,
                "tool_calls_used": max(0, state.get("tool_calls_used", 0) - 4),
                "messages": [{"role": "user", "content": (
                    f"The approved action {p['tool']}({json.dumps(p['args'])}) ran but did not fix the problem: "
                    f"{verification['note']}. Investigate again from here; you have up to 4 more tool calls."
                )}],
            }  # fmt: skip
    return update


async def _poll_health(ctx: Ctx, state: State) -> dict[str, Any]:
    service = state["triage"]["service"]
    leak_service = (
        state.get("hypothesis", {}).get("service")
        if state.get("hypothesis", {}).get("category") == "memory_leak"
        else None
    )
    checks: list[str] = []
    for attempt in range(1, ctx.verify_attempts + 1):
        text, err = await ctx.tools.call("get_service_health", {"service": service, "window": ctx.verify_window})
        ok, why = (False, text[:200]) if err else health_ok(json.loads(text))
        if ok and leak_service:
            text, err = await ctx.tools.call(
                "get_resource_usage", {"service": leak_service, "window": ctx.verify_window}
            )
            mem_ok, mem_why = (False, text[:200]) if err else memory_ok(json.loads(text))
            ok, why = mem_ok, f"{why}; {mem_why}"
        checks.append(f"attempt {attempt}: {why}")
        if ok:
            return {"healthy": True, "attempts": attempt, "note": why, "checks": checks}
        if attempt < ctx.verify_attempts and ctx.verify_interval_s:
            await asyncio.sleep(ctx.verify_interval_s)
    return {"healthy": False, "attempts": ctx.verify_attempts, "note": checks[-1].split(": ", 1)[1], "checks": checks}


def final_status(state: State) -> tuple[str, str]:
    """(incident status, outcome) for the end of the run."""
    if state.get("triage", {}).get("is_noise"):
        return "closed", "known_noise"
    kind = state.get("proposal", {}).get("kind")
    if kind == "no_action":
        return "closed", "no_action"
    if kind == "escalate" or not kind:
        return "escalated", "escalated"
    decision = state.get("decision", {}).get("status")
    if decision != "approved":
        return "escalated", f"proposal_{decision or 'not_decided'}"
    if not state.get("action_result", {}).get("ok"):
        return "escalated", "action_failed"
    if state.get("verification", {}).get("healthy") is False:
        return "escalated", "fix_did_not_work"
    if state["action_result"].get("simulated"):
        return "resolved", "resolved_simulated"
    return "resolved", "resolved_in_replay" if state["action_result"].get("replayed") else "resolved"


async def write_report(state: State, runtime: Runtime[Ctx]) -> dict[str, Any]:
    ctx = runtime.context
    await _emit(ctx, state, "node_started", "write_report")
    status, outcome = final_status(state)
    record = {
        k: state.get(k) for k in ("triage", "hypothesis", "proposal", "decision", "action_result", "verification")
    }
    system, version = _system("write_report")
    user = (f"Alert:\n{_alert_brief(state)}\n\nRecord:\n{json.dumps(record, default=str)}\n\n"
            f"Evidence:\n{_evidence_text(state, 400)}\n\nOutcome code: {outcome}")  # fmt: skip
    report, calls = await ctx.llm.complete_structured(
        "fast", [system, {"role": "user", "content": user}], IncidentReport,
        incident_id=_iid(state), node="write_report", prompt_version=version,
    )  # fmt: skip
    await _llm_events(ctx, state, "write_report", calls)
    await incidents.update(ctx.pool, _iid(state), status=status, report=report.model_dump())  # type: ignore[arg-type]
    if ctx.index_reports:
        await _index_report(ctx, state, report)
    await _emit(ctx, state, "node_finished", "write_report", output=report.model_dump())
    await _emit(ctx, state, "run_finished", outcome=outcome, status=status)
    return {"report": report.model_dump()}


async def _index_report(ctx: Ctx, state: State, r: IncidentReport) -> None:
    """Add the report to the knowledge base so similar future alerts can find it. Best effort."""
    service = state.get("hypothesis", {}).get("service") or state.get("triage", {}).get("service", "general")
    md = (f"---\nservice: {service}\nkind: incident_report\n---\n# {r.title}\n\n{r.summary}\n\n## Cause\n{r.cause}\n\n"
          f"## Evidence\n" + "\n".join(f"- {e}" for e in r.evidence) + f"\n\n## Action\n{r.action}\n\n"
          f"## Outcome\n{r.outcome}\n")  # fmt: skip
    try:
        await ingest_text(ctx.pool, f"incidents/{state['incident_id']}", md, f"incident:{state['incident_id']}")
    except Exception as exc:
        await _emit(ctx, state, "warning", "write_report", detail=f"report not indexed: {exc}"[:300])


# ── routing ──────────────────────────────────────────────────────────────────
def after_triage(state: State) -> Literal["noise", "real"]:
    return "noise" if state["triage"]["is_noise"] else "real"


def after_investigate(state: State) -> Literal["tools", "done"]:
    last = state["messages"][-1]
    return "tools" if last.get("tool_calls") else "done"


def after_proposal(state: State) -> Literal["action", "other"]:
    return "action" if state["proposal"]["kind"] == "action" else "other"


def after_decision(state: State) -> Literal["approved", "other"]:
    return "approved" if state["decision"]["status"] == "approved" else "other"


def after_verify(state: State) -> Literal["healthy", "still_failing", "give_up"]:
    # verify itself decides whether to look again (and records it), so routing can't disagree with it.
    v = state.get("verification", {})
    if v.get("reinvestigate"):
        return "still_failing"
    return "give_up" if v.get("healthy") is False else "healthy"


def build_graph(checkpointer: BaseCheckpointSaver[Any] | None = None) -> CompiledStateGraph[Any, Any, Any, Any]:
    b = StateGraph(State, context_schema=Ctx)
    for fn in (triage, retrieve_context, investigate, read_tools, hypothesize, propose_fix, await_approval,
               execute, verify, write_report):  # fmt: skip
        b.add_node(fn.__name__, fn)
    b.add_edge(START, "triage")
    b.add_conditional_edges("triage", after_triage, {"noise": "write_report", "real": "retrieve_context"})
    b.add_edge("retrieve_context", "investigate")
    b.add_conditional_edges("investigate", after_investigate, {"tools": "read_tools", "done": "hypothesize"})
    b.add_edge("read_tools", "investigate")
    b.add_edge("hypothesize", "propose_fix")
    b.add_conditional_edges("propose_fix", after_proposal, {"action": "await_approval", "other": "write_report"})
    b.add_conditional_edges("await_approval", after_decision, {"approved": "execute", "other": "write_report"})
    b.add_edge("execute", "verify")
    b.add_conditional_edges(
        "verify", after_verify, {"healthy": "write_report", "still_failing": "investigate", "give_up": "write_report"}
    )
    b.add_edge("write_report", END)
    return b.compile(checkpointer=checkpointer)


def fallback_report(state: dict[str, Any], error: str) -> IncidentReport:
    """A report written without a model, for runs stopped by an outage or a limit: what was found, why it stopped."""
    hypothesis = state.get("hypothesis") or {}
    evidence = [f"{e['id']} {e['tool']}({json.dumps(e['args'])})" for e in state.get("evidence", [])][:10]
    return IncidentReport(
        title=f"Escalated: investigation stopped ({error.split(':')[0]})",
        summary=f"The agent stopped before finishing: {error}",
        cause=hypothesis.get("summary", "not determined"),
        evidence=evidence or ["no tool calls were made"],
        action="No action was taken. Handed to a person.",
        outcome="Escalated automatically; this report was written without a model.",
        follow_ups=["Continue the investigation from the evidence above."],
    )


# ── the runner the API uses ──────────────────────────────────────────────────
class LangGraphAgent:
    """Implements the RunManager's Agent interface (start/resume) on top of the graph."""

    RECURSION_LIMIT = 60

    def __init__(self, graph: CompiledStateGraph[Any, Any, Any, Any], ctx: Ctx) -> None:
        self.graph, self.ctx = graph, ctx

    def _cfg(self, incident_id: UUID) -> dict[str, Any]:
        return {"configurable": {"thread_id": str(incident_id)}, "recursion_limit": self.RECURSION_LIMIT}

    async def start(self, incident_id: UUID) -> None:
        snapshot = await self.graph.aget_state(self._cfg(incident_id))  # type: ignore[arg-type]
        if snapshot.next:
            if snapshot.interrupts:
                return  # waiting for a person; nothing to do until a decision arrives
            await self._run(None, incident_id)  # crashed mid-run: continue from the last checkpoint
            return
        inc = await incidents.get(self.ctx.pool, incident_id)
        assert inc is not None
        await self.ctx.events.append(incident_id, "run_started", {"agent": "langgraph"})
        await self._run({"incident_id": str(incident_id), "alert": inc.alert}, incident_id)

    async def resume(self, incident_id: UUID, approval: Approval) -> None:
        decision = {"approval_id": str(approval.id), "status": approval.status,
                    "decided_by": approval.decided_by, "reason": approval.reason}  # fmt: skip
        await self._run(Command(resume=decision), incident_id)

    async def _run(self, payload: Any, incident_id: UUID) -> None:
        try:
            cfg: Any = self._cfg(incident_id)
            async for _ in self.graph.astream(payload, cfg, context=self.ctx, stream_mode="updates"):
                pass
        except (LLMUnavailable, BudgetExceeded, StructuredOutputError) as exc:
            # The run can't continue safely: hand it to a person with the reason and what was found so far.
            error = f"{type(exc).__name__}: {exc}"[:500]
            snapshot = await self.graph.aget_state(self._cfg(incident_id))  # type: ignore[arg-type]
            report = fallback_report(snapshot.values, error)
            await incidents.update(self.ctx.pool, incident_id, status="escalated", report=report.model_dump())
            await self.ctx.events.append(incident_id, "run_failed", {"error": error})
