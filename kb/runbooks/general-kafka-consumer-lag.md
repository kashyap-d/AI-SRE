---
service: general
kind: runbook
---
# Kafka consumer lag

A consumer group is falling behind the producer.

## Investigate
- Is the consumer slow (members present, lag growing steadily) or dead (zero members, lag growing linearly)?
- Slow: check the consumer's latency per record and recent deploys.
- Dead: check the consumer's logs for why it left the group.

## Decide
- Slow consumer after a deploy: roll back the deploy.
- Dead consumer: escalate; restarting may rejoin the group but hides the cause.
