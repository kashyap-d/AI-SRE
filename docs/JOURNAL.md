# Build journal

Notable decisions and challenges, newest first. Kept short on purpose.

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
