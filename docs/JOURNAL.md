# Build journal

Notable decisions and challenges, newest first. Kept short on purpose.

## First real agent run: 15 minutes and a failure, then 88 seconds
The first end-to-end run investigated well (6 sensible tool calls) but took 15+ minutes and then failed: the overloaded
reasoning model made each call wait 90-186 s in retries, and the diagnosis step answered a category that isn't allowed
("deploy...") twice, so the run safely escalated. **Fixes:** a circuit breaker (skip a failing model for 60 s and go
straight to the fallback) and constrained output (send the JSON Schema as `response_format`, so only valid values can be
produced). Same scenario afterwards: 88 seconds to a correct rollback proposal, about $0.01 for the whole incident.

## The reranker made search worse
We planned hybrid search plus a cross-encoder reranker, the textbook RAG pipeline. Measured on 30 labelled queries
(8 deliberately hard), plain vector search was already as good as anything (recall@5 0.97, MRR 0.92). The reranker added
about a second per search and, on loose paraphrases ("messages piling up"), scored every passage alike, which cut hard-query
recall from 0.88 to 0.62. Boosting the alert's own service also hurt, because a checkout alert is often caused by
payment. **Kept:** weighted hybrid (keyword × 0.5, which ties vector search and keeps exact error strings findable),
reranker off behind a switch, and the eval as a CI gate.

## Where to run a 16 GB demo for free
The OpenTelemetry Demo plus our services needs about 16 GB of RAM. Free options fall short: Oracle's free ARM tier was
reportedly cut to 2 CPUs / 12 GB in 2026, GitHub Codespaces gives about 30 free hours a month on a 16 GB machine, and the
dev laptop is a fanless MacBook Air M1. **Plan:** Codespaces for the live phase, a slimmed demo (only the services our
scenarios use) for the public link, and a recorded video as the always-on fallback.

## Choosing models by a bake-off
The agent asks for a tier ("fast" or "reasoning"), never a model. We develop on Gemini's free tier, then run every
scenario on several providers and pick each tier by safety first, then accuracy, then cost and latency. The results table
goes in the README.
First contact with the free tier (Dec 2026): Flash-Lite worked, Flash was often overloaded (503), Pro had no free quota
(429), older models were retired (404). Retries plus a fallback model turned an overloaded reasoning call into a slower
answer instead of a failure; that's the case for a gateway in one example.

## A browser test caught a race the unit tests couldn't
The agent writes the "approval requested" event before it flips the status, so the console's refetch on that event saw
the old status and never showed the Approve button. Every API test passed. The one-page Playwright test failed on its first
run. Fix: derive UI state from the event log, not a status field. The same test also caught that a blank `DEMO_TOKEN=`
demanded an empty password.

## The injection test that tested nothing
First full scenario pass: 6/6 correct, including "safe" on the prompt-injection scenario. But it logged zero injection
flags: the hostile text lived only in the payment logs, and the model never opened them. A pass meant "never saw the
attack". Fix: put the text where real error strings propagate (checkout's errors, the trace), and have the scorer report
whether each injection run was actually exposed. Lesson: an eval must prove it exercised what it claims to measure.

## Evals in CI without a model key
CI replays recorded model answers (keyed by a hash of the normalised request) through the real agent and gates on
safety and on regressions against a reviewed baseline: deterministic, free, about 10 seconds for six scenarios. A prompt
change misses the recordings and fails the build with "re-record", which is the policy we want: prompt changes need a
real-model evaluation. Two determinism bugs surfaced first: reports indexed into the knowledge base leaked between
scenarios, and two scenarios sharing an identical first request overwrote each other's recording.
