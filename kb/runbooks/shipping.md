---
service: shipping
kind: runbook
---
# shipping

Rust service quoting and shipping orders; calls quote for prices.

**Depends on:** quote.

## Symptoms and checks
- Slow international quotes: check shipping p95 and quote latency; international requests are slower by design but not by seconds.
- Shipping slow while a frontend deploy happened recently is a coincidence unless traces show frontend spans failing.

## Actions
- Quote or shipping slowdown with no shipping change: escalate to the shipping owners with latency evidence.
- Do not roll back unrelated services because they deployed recently.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
