---
service: currency
kind: runbook
---
# currency

C++ service converting prices between currencies.

**Depends on:** none.

## Symptoms and checks
- Errors here break checkout totals; check checkout traces for `Convert` spans.

## Actions
- Bad deploy: roll back. Otherwise escalate.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
