---
service: payment
kind: runbook
---
# payment

Node.js service that charges cards for checkout through a card processor client.

**Depends on:** card processor (external, simulated).

## Symptoms and checks
- Error rate on `oteldemo.PaymentService/Charge` above 5% is user-facing: every failed charge is a failed order.
- Log pattern `charge failed: card processor client` points at the processor client; check which client version is running (`card processor client initialised version=`).
- Payment unreachable (connection refused, no spans from payment) is different from charges failing: the first is availability, the second is behaviour.

## Actions
- Errors began within minutes of a payment deploy or config change and logs reference the changed component: roll back that change. Low risk, fast to verify.
- Payment unreachable with no recent change: escalate to the payment owners with evidence; a restart rarely fixes it.
- Never retry charges manually.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
