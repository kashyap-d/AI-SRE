---
service: accounting
kind: runbook
---
# accounting

C# service consuming orders from Kafka to record transactions.

**Depends on:** kafka.

## Symptoms and checks
- Consumer lag on the orders topic shows as accounting falling behind; it does not affect customers directly.

## Actions
- Lag after an accounting deploy: roll back. Otherwise escalate.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
