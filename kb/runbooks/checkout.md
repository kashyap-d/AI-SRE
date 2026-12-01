---
service: checkout
kind: runbook
---
# checkout

Go service that places orders: gets the cart, converts currency, quotes shipping, charges payment, sends the confirmation email, and publishes the order to Kafka.

**Depends on:** cart, product-catalog, currency, shipping, payment, email, kafka (orders topic).

## Symptoms and checks
- Checkout errors are almost always a downstream failure. Use top_errors on checkout, then get_trace on a sample to find the failing hop.
- `failed to charge card` means payment failed; investigate payment, not checkout.
- Checkout latency rising with no errors: look at email (confirmation is sent inline) and shipping.

## Actions
- Downstream dependency failing: fix the dependency; do not roll back checkout unless checkout itself changed.
- Checkout deploy right before errors and failing spans are in checkout: roll back the checkout change.

## Escalate when
- No recent change explains the symptom, or the evidence is contradictory.
- The fix would need a code change, data repair or a database operation.
