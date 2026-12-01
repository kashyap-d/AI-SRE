---
service: general
kind: runbook
---
# High latency

p95 latency is above threshold.

## Investigate
- `get_service_health`: is it slow, failing, or busier than usual? Higher traffic with flat errors is load, not a fault.
- `get_trace` on a slow request: find the span with the largest duration; that service is the bottleneck.
- `get_resource_usage` on the bottleneck: CPU near 100% means saturation; memory rising means a leak or cache growth.
- Database-backed services: look for lock waits in postgresql logs.

## Decide
- Recent change to the bottleneck service: roll back.
- Saturation from load: no action if errors stay low; otherwise escalate for scaling.
