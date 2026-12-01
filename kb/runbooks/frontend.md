---
service: frontend
kind: runbook
---
# frontend

Next.js web app and API for the shop; entry point behind frontend-proxy (Envoy).

**Depends on:** product-catalog, cart, checkout, currency, recommendation, ad, shipping.

## Symptoms and checks
- 5xx on `POST /api/checkout` usually come from checkout, not the frontend itself: open a sample trace before acting.
- A request-rate jump with flat error rate is usually load (campaign, load test), not a fault.
- Slow pages with healthy backends: check frontend CPU with get_resource_usage.

## Actions
- Bad frontend deploy (errors start right after a frontend change and traces fail inside frontend spans): roll back the change.
- Traffic surge: no action if error rate stays under 1% and p95 under 1 s; tell the team.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
