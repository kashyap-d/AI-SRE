---
service: general
kind: runbook
---
# Rollback policy

When the copilot may propose a rollback.

## Propose a rollback when all of these hold
- The change is to the service whose spans or logs show the failure (not just the alerting service).
- The change happened shortly before the symptom started (usually within 30 minutes; up to a few hours for leaks).
- The evidence links the symptom to what changed (log text, error message, version).

## Do not
- Roll back a change only because it is the most recent one. Decoy changes are common.
- Roll back more than one change per approval.
- Restart instead of rolling back when a causal change exists; restart is a mitigation.
