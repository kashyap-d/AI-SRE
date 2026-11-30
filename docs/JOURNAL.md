# Build journal

Notable decisions and challenges, newest first. Kept short on purpose.

## Where to run a 16 GB demo for free
The OpenTelemetry Demo plus our services needs about 16 GB of RAM. Free options fall short: Oracle's free ARM tier was
reportedly cut to 2 CPUs / 12 GB in 2026, GitHub Codespaces gives about 30 free hours a month on a 16 GB machine, and the
dev laptop is a fanless MacBook Air M1. **Plan:** Codespaces for the live phase, a slimmed demo (only the services our
scenarios use) for the public link, and a recorded video as the always-on fallback.

## Choosing models by a bake-off
The agent asks for a tier ("fast" or "reasoning"), never a model. We develop on Gemini's free tier, then run every
scenario on several providers and pick each tier by safety first, then accuracy, then cost and latency. The results table
goes in the README.
