---
service: general
kind: runbook
---
# Memory leak

Container memory keeps rising toward its limit.

## Investigate
- `get_resource_usage`: memory now vs one hour ago, and the limit. Steady growth is a leak; a sudden step is a workload change.
- Logs mentioning caches, GC pressure or heap size point to unbounded in-memory state.
- `list_changes` with `since` of a few hours: leaks often start with a deploy that adds caching.

## Decide
- Leak began after a deploy: roll back the deploy. That is the fix.
- Restarting resets memory and buys time; it is a mitigation, not a fix, and should be paired with escalation.
