# 07 · The LangGraph agent

**What was built:** the real agent, replacing the stub. A LangGraph state machine triages the alert, pulls relevant
runbooks, investigates with read-only MCP tools, states a diagnosis grounded in evidence, proposes one fix, pauses for a
person's approval, then (simulated until milestone 8) executes, verifies and writes an incident report that goes into the
knowledge base. It ran end to end on the payment scenario with Gemini: correct diagnosis and the correct rollback in
88 seconds, about $0.01 per incident.

## Files to read (in this order)
| File | What it does |
|---|---|
| `agent/schemas.py` | What each step must return: Triage, RootCause, RemediationProposal, IncidentReport |
| `agent/prompts/*.md` | One versioned system prompt per step |
| `agent/tools.py` | Read-only MCP tools, evidence ids, compact untrusted results |
| `agent/graph.py` | State, nodes, safety rules in code, wiring, and the runner the API uses |
| `agent/runtime.py` | Postgres checkpointer, toolbox and gateway assembled for the API |
| `tests/test_agent.py` | Every path with a scripted model: pause/resume, restart, rejection, policy, budgets |

## How a run flows
```
triage → retrieve_context → investigate ⇄ read_tools → hypothesize → propose_fix
       → await_approval (interrupt) → execute → verify → write_report
```
Known noise, escalations, `no_action` and rejections all go to `write_report`.

## Concepts

**1. Typed state, small nodes.** Each node is an `async` function that gets the state and a runtime context (database,
event log, model gateway, tools) and returns only the fields it changes. `messages` and `evidence` use an append reducer,
so tool results accumulate instead of overwriting each other.

**2. The investigate loop.** `investigate` calls the reasoning tier *with tools*. If the model asks for tools, `read_tools`
runs them (within the tool budget) and control returns to `investigate`; when it answers in plain text, the loop ends. Each
pass is checkpointed. Every tool result gets an id (`ev_3`) and is shown to the model as
`<tool_output evidence="ev_3" trust="untrusted">…`, so the diagnosis can cite exactly what it used.

**3. Safety rules live in code, after the model answers.**
- A diagnosis citing evidence ids that don't exist has its confidence capped at 0.3.
- A proposal becomes an escalation if confidence is under 0.6, the change id never appeared in the investigation, or the
  service name isn't real. A `guardrail` event records why.
- `execute` sends exactly the approved call. No model runs after a person says yes.
- Every requested tool call gets an answer; calls past the budget are answered "not run" and never executed.

**4. Pause and resume, durably.** `await_approval` calls `interrupt()`. LangGraph checkpoints the state in Postgres and the
run stops; the API resumes it with `Command(resume=decision)` minutes or hours later, even after a restart (tested with a
brand-new agent instance). Because the node re-runs from its first line on resume, everything before `interrupt()` is
idempotent: the approval id is a UUIDv5 of the incident and the exact proposed call, so the re-run finds the same approval
instead of creating a second one (tested).

**5. What the first real run taught.**
| | First run | After the fixes |
|---|---|---|
| Time to approval request | never (failed after 15+ min) | 88 s |
| Slowest model call | 186 s (retrying an overloaded model) | 50 s; fallback calls 1–6 s |
| Diagnosis | invalid category "deploy…", twice → escalated | `bad_change` in payment, confidence 0.9 |
| Cost | — | about $0.01 for the whole incident |

- **Circuit breaker:** after one failure a model is skipped for 60 s and calls go straight to the fallback.
- **Constrained decoding:** structured steps send the JSON Schema as `response_format`, so the model can only produce
  allowed values. Describing the schema in the prompt was not enough.

**6. Small things that broke, and why they matter.**
- Prompts containing JSON examples crashed `str.format` (curly braces); placeholders are now replaced explicitly.
- Gemini 3 rejects tool-call follow-ups that drop hidden "thought signatures"; the conversation is stored verbatim.
- The MCP adapter puts tool annotations directly in `metadata`; the toolbox filter assumed a nested key and found no
  tools. Only the live run caught it, so there's now a test against real servers.

## Try it
Start the MCP servers in one terminal:
```bash
MCP_SCENARIO=payment-bad-deploy make mcp
```
Start the API with the real agent in another (on your laptop `.env.local` provides the Gemini key and models):
```bash
AGENT_MODE=langgraph make run
```
Post an alert, watch the stream, then approve, using the `curl` commands from `docs/learn/03-api-skeleton.md`.

**Predict, then change:** in `agent/graph.py` set `MIN_CONFIDENCE_TO_ACT = 0.95` and run `make test`. Predict which test
fails and why. (Answer: the happy-path tests: the scripted diagnosis has confidence 0.9, so the proposal becomes an
escalation and no approval is requested.) Revert afterwards.

## Interview questions you should be able to answer
1. **Why a state machine instead of one agent loop with all tools?** Each step has a job, a typed output and its own
   tools; the only open-ended part is a bounded investigation; actions are only reachable after approval; every step is
   checkpointed and testable.
2. **How does the approval pause survive a restart?** `interrupt()` plus a Postgres checkpointer keyed by incident id;
   resuming re-runs the approval node, which is idempotent thanks to a deterministic approval id.
3. **How do you stop the model from acting on a hallucinated diagnosis?** Evidence ids are checked against what was
   actually collected; unsupported diagnoses lose confidence; low-confidence proposals become escalations; change ids must
   have been seen; a person approves the exact call.
4. **What went wrong in your first real run, and what did you change?** Retries on an overloaded model and an invalid
   enum from the model. Circuit breaker plus constrained decoding: from a failed 15-minute run to 88 seconds and a correct
   answer.
5. **How do you test an agent deterministically?** Script the model's answers per step and fake the tools, but keep the
   real graph, checkpointer, database and event log; then run real-model scenarios separately as evals.
