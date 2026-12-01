---
service: general
kind: runbook
---
# Escalation

When to hand off to a person instead of acting.

- No change explains the symptom.
- The fix would need a code change, data repair, database operation or scaling decision.
- Evidence is contradictory or confidence is low.

An escalation should include: the failing service and operation, a sample trace id, the top log groups with counts, recent changes considered and why they were ruled out, and what was not checked.
