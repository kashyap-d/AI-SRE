---
service: ad
kind: runbook
---
# ad

Java service serving ads by category.

**Depends on:** none.

## Symptoms and checks
- High CPU or long GC pauses show as ad latency; check get_resource_usage and JVM metrics.
- Ad failures are low impact: ads are optional on the page.

## Actions
- CPU saturation without a recent change: escalate; restarting buys minutes, not a fix.
- Bad ad deploy: roll back.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
