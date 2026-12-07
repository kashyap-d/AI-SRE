# 08 · Remediation server and verification

**What was built:** the hands of the system and the check that the hands did the right thing. A separate MCP server is
the only component that can change anything (roll back a change, restart a service), and it refuses every call that
isn't backed by a person's approval of *exactly that call*, checked in the database by the server itself. After an
approved fix, the agent's `verify` step polls health with fixed rules and decides whether it worked. If it didn't, the
agent looks once more and can't propose the same failed fix again.

Both lab scenarios now run end to end with Gemini: payment (rollback → checkout errors back to 0.3%) and email memory leak
(rollback → memory 870 MB → 200 MB), each resolved for under a cent.

## Files to read (in this order)
| File | What it does |
|---|---|
| `mcp_servers/remediation/server.py` | Two destructive tools, `claim_approval`, the audit log, live and replay executors |
| `agent/remediation.py` | The agent's connection to it; `health_ok` and `memory_ok` rules |
| `agent/graph.py` (`execute`, `verify`, `enforce_policy`) | Exact-call execution, polling verification, no repeated failed fix |
| `mcp_servers/common/core.py` (`FixtureStore.apply`) | Replay "after" states |
| `tests/test_remediation.py` | Every refusal case, concurrency, executors, and a full over-HTTP test |

## Concepts

**1. Defense in depth, now complete.** An action needs all four layers to agree:
1. Only the `execute` step holds the remediation connection; investigation never sees these tools.
2. Code policy turns weak or unsupported proposals into escalations (milestone 7).
3. A person approves the exact tool and arguments in the console.
4. **The remediation server re-checks that approval itself:** it exists, is `approved`, isn't expired, was never used, and
   the tool and argument hash match. This holds even if the agent process were compromised, because the server trusts
   the database, not the caller.

**2. Single use, atomically.** `UPDATE approvals SET used_at = now() WHERE id = $1 AND used_at IS NULL` either claims the
approval or matches nothing. Five simultaneous calls with one approval apply exactly once (tested). An approval for a
rollback can't be spent on a restart (different tool and argument hash).

**3. Audit everything.** Every attempt, applied, refused or failed, is written to `remediation_audit` with the reason.
"Who changed production, when, under which approval" is answerable from one table.

**4. Blast radius.** The server restarts only application services, never Kafka, Postgres or Valkey; it can only roll back
changes that have a recorded revert. In live mode it would act through a Docker socket proxy and flagd-ui, and only its
database role can read the change-to-flag mapping.

**5. Verification is code, not a model's opinion.** After the fix, `verify` polls the alerting service's health:
healthy means error rate at most max(1%, twice the pre-incident rate) and p95 at most max(1.5x, +100 ms) of before.
For memory leaks it also requires memory under 70% of the limit. Live metrics lag, so it polls several times
(`VERIFY_ATTEMPTS`, `VERIFY_INTERVAL_S`).

**6. When the fix doesn't work.** The failed action is recorded, the agent gets one more investigation round with a few
extra tool calls, and policy refuses to propose the same action again; a second failure escalates. Nothing is retried
automatically. (A bug found here: `verify` incremented the round counter and routing then read the counter and never
re-investigated. Now `verify` records the decision itself, so the two can't disagree.)

**7. Replay "after" states.** Fixtures describe how the system looks once a specific action has taken effect
(`after.rollback_change:chg_0192`). In replay mode the remediation server tells the telemetry server what was applied.
The right fix heals the replayed system; the decoy rollback has no after-state, so verification sees the errors continue.
Outcomes say `resolved_in_replay`, so nobody mistakes a lab result for a production fix.

## Try it
Run all three servers:
```bash
MCP_SCENARIO=payment-bad-deploy make mcp
```
Then the API with the agent (replay can verify instantly):
```bash
AGENT_MODE=langgraph VERIFY_INTERVAL_S=0 make run
```
After approving an incident, see what the server did and why:
```bash
psql "$DATABASE_URL" -c "SELECT at, outcome, tool, args, detail FROM remediation_audit ORDER BY id DESC LIMIT 5"
```

**Predict, then change:** in `mcp_servers/remediation/server.py`, delete the `AND used_at IS NULL` condition from the
claim query. Predict which test fails and what that would mean in production. (Answer:
`test_concurrent_calls_with_one_approval_apply_once`, and in production one approval could trigger the same restart
several times.) Revert afterwards.

## Interview questions you should be able to answer
1. **How do you guarantee nothing changes production without approval, even if the agent is compromised?** The only
   write-capable component is a separate server that verifies the approval in the database itself, for the exact tool
   and argument hash, single-use and unexpired, and audits every attempt.
2. **What stops a double execution?** An atomic conditional update claims the approval; concurrent callers lose.
3. **How do you know a fix worked?** Deterministic health rules against pre-incident baselines, polled because metrics
   lag, plus memory for leaks; no model involved.
4. **What happens if the fix doesn't work?** One more investigation round with a small extra tool budget; the same
   action can't be proposed again; then escalate. No automatic retries of destructive actions.
5. **How do you test remediation without a real system?** A replay executor plus fixture after-states per action: the
   right fix heals the replay, a wrong one doesn't, so verification and re-investigation are exercised for real.
