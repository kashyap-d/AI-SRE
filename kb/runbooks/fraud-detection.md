---
service: fraud-detection
kind: runbook
---
# fraud-detection

Kotlin service consuming orders from Kafka to score fraud.

**Depends on:** kafka.

## Symptoms and checks
- Consumer lag climbing steadily means fraud-detection drains slower than checkout produces.
- Lag with zero members in the consumer group means the consumer stopped polling (dead), not slow.

## Actions
- Slow consumer right after a fraud-detection deploy: roll back the deploy.
- Dead consumer (no group members): escalate; check its logs for why it left the group.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
