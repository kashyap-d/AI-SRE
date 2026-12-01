---
service: cart
kind: runbook
---
# cart

C# (.NET) service storing carts in Valkey (Redis-compatible).

**Depends on:** valkey-cart.

## Symptoms and checks
- Cart errors show up as `GetCart`/`AddItem` failures in checkout and frontend traces.
- Partial failures (for example 25% of calls) after a config change point to the change; failures with Valkey errors point to Valkey.
- Failing readiness probe: check cart logs for startup errors.

## Actions
- Recent cart config change and errors match it: roll back the change.
- Valkey down or out of memory: escalate; restarting cart does not help.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
