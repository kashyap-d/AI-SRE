---
service: recommendation
kind: runbook
---
# recommendation

Service returning product recommendations, with an in-process cache.

**Depends on:** product-catalog.

## Symptoms and checks
- Cache failures raise latency and CPU but rarely errors.
- A cache config change followed by rising latency or memory is the usual cause.

## Actions
- Recent cache config change: roll it back.
- No change: escalate; restart is only a temporary mitigation.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
