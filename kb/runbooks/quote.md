---
service: quote
kind: runbook
---
# quote

PHP service computing shipping prices.

**Depends on:** none.

## Symptoms and checks
- Latency here shows up as shipping latency.

## Actions
- Bad deploy: roll back; otherwise escalate.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
