---
service: general
kind: runbook
---
# High error rate

A service's error rate is above its alert threshold.

## Investigate
1. `get_service_health` on the alerting service: compare error rate with one hour ago.
2. `top_errors` to find the failing operation and a sample trace id.
3. `get_trace` on the sample: the deepest failing span is usually the cause; services above it only pass the error up.
4. `search_logs` on the service that owns the failing span, with words from its error message.
5. `list_changes` for that service: a deploy or config change shortly before errors started is a strong lead.

## Decide
- Errors start within about 30 minutes after a change to the failing service, and logs or traces point at what changed: roll back that change.
- No matching change: escalate with the failing operation, sample trace and log groups.
