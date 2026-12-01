---
service: general
kind: runbook
---
# Traffic spike

Request rate is far above normal.

## Investigate
- `get_service_health` on frontend and frontend-proxy: rate vs one hour ago, error rate and p95.
- Load generator or campaign logs explain planned spikes.

## Decide
- Error rate under 1% and p95 under 1 s: the system is coping. Take no action; record it and inform the team.
- Errors or latency climbing: escalate for scaling or rate limiting. Do not roll back unrelated deploys.
