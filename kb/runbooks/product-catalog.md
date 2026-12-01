---
service: product-catalog
kind: runbook
---
# product-catalog

Go service serving products from Postgres.

**Depends on:** postgresql.

## Symptoms and checks
- Slow product pages and slow `GetProduct`: check database lock waits in postgresql logs (blocking pids, wait_event Lock).
- Failure on one specific product id is a data or code-path bug, not an outage.

## Actions
- Lock contention: escalate with the blocking query and pids from logs; do not restart the database.
- Bad catalog deploy: roll back.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
