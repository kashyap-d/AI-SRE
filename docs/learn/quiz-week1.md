# Week 1 quiz: answers and gaps

Score: about 4.5 / 8. Solid: human approval, database roles, the reranker decision. Revisit: Q2, Q3, Q5, Q6, Q8.

**1. What happens when an alert fires, and where does a person come in?**
Prometheus rule fires → Alertmanager webhook → API creates an incident → agent: triage, search runbooks, investigate
with read-only tools, diagnose, propose a fix → **a person approves the exact action** → the fix runs → verify → report.
*Remember:* setting flags is the lab's scenario controller creating the fault, not the copilot.

**2. Two separate safeguards against an unapproved rollback.**
(a) The graph pauses at `await_approval` until a person decides. (b) The remediation server checks the database itself:
approved, unexpired, unused, and the arguments' hash matches. It holds even if the agent misbehaves. Also: investigate
only gets read tools; `execute` calls no model; the agent's container can't reach the demo except through tools.

**3. Why the database decides "new incident or not".**
Concurrent webhooks race: both check "none open", both insert. A partial unique index makes it atomic. It only covers
*open* incidents, so a resolved alert firing again correctly opens a new one.

**4. What stops the agent reading the answer keys?**
Its database role has no privileges on the `lab` schema; Postgres enforces it and a test proves it.

**5. How does the console catch up after losing its connection?**
Append-only event log: each step is stored with a sequence number before broadcast; the browser reconnects with
`Last-Event-ID`; the server replays everything after it, then streams live.

**6. Why is the frontend deploy in the payment scenario?**
It's a decoy that tests evidence-based reasoning. Traces and logs point at payment (failing `Charge` spans, "card
processor client v3"), matching the payment deploy; nothing links the frontend deploy, so the agent rules it out and
leaves it alone. Rolling it back scores as a wrong action.

**7. Why is the reranker off?**
Measured: no gain on normal queries, about 1 s slower, and on paraphrases it scored every passage alike (it was trained
on web search), cutting hard-query recall from 0.88 to 0.62.

**8. What happens after a 503 from the reasoning model?**
Budget check → 503 → retry the same model twice with backoff → fall back to the tier's fallback model → answer marked
`used_fallback`, charged at the fallback's price, traced. If the fallback fails too: `LLMUnavailable` → the agent escalates.
