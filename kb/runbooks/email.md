---
service: email
kind: runbook
---
# email

Ruby service sending order confirmation emails; called by checkout during PlaceOrder.

**Depends on:** none.

## Symptoms and checks
- Memory climbing steadily toward the container limit is a leak; check get_resource_usage now vs one hour ago.
- Log pattern `GC pressure high` and growing `template cache size` point to an unbounded in-memory cache.
- Email slowness makes checkout slower because confirmations are sent inline.

## Actions
- Leak that began after an email deploy: roll back the deploy (the fix).
- Restarting email resets memory and is an acceptable short-term mitigation, but the leak returns; prefer rollback when a causal change exists.
- Leak with no recent change: restart as mitigation and escalate.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
