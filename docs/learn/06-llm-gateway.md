# 06 · LLM gateway

**What was built:** the one door every model call goes through. Agent steps ask for a **tier** ("fast" or
"reasoning"), never a model. The gateway maps tiers to models from configuration, retries transient errors, falls back to
a second model, checks and charges the spend budget, returns validated structured output, and traces each call in
Langfuse.

## Files to read (in this order)
| File | What it does |
|---|---|
| `llm/gateway.py` | Tiers → models, LiteLLM Router (retries, fallbacks), cost, `complete` and `complete_structured` |
| `llm/budget.py` | Per-incident budget and daily cap, stored on `incidents.cost_usd` |
| `llm/tracing.py` | Langfuse generations with session = incident; a no-op tracer when keys are absent |
| `migrations/003_cost_precision.sql` | A bug the budget test found (see concept 6) |
| `tests/test_llm.py` | Routing, fallback, cost, budgets, structured output, tracing; one opt-in real call |

## Concepts

**1. Tiers, not models.** `FAST_MODEL`, `REASONING_MODEL` and their fallbacks are environment variables. Swapping
Gemini for Claude, OpenAI or a local Ollama model is a config change, and the model bake-off is "run the eval suite with
different env values". Development defaults: `gemini/gemini-3.5-flash-lite` (fast) and `gemini/gemini-3.8-flash`
(reasoning, falling back to Flash-Lite).

**2. What the free tier actually looked like.** One small call to each model (December 2026):
| Model | Result |
|---|---|
| gemini-3.5-flash-lite | answered in about 1 s |
| gemini-3.5-flash, 3.8-flash, flash-latest | 503 "high demand" |
| gemini-3.1-pro-preview, pro-latest | 429 no free quota |
| gemini-2.5-flash | 404 retired for new users |

**3. Retries and fallback.** LiteLLM's Router retries transient errors (503, 429) with backoff, then sends the call to
the tier's fallback model. Seen live: the reasoning call hit an overloaded Gemini 3.8 Flash, retried, and was answered by
Flash-Lite 9 seconds later, marked `used_fallback`. Without a gateway that incident would have failed.

**4. Structured output.** `complete_structured(tier, messages, Schema)` shows the model the JSON Schema, asks for JSON
mode, validates with Pydantic, and on failure retries **once** with the validation error in the conversation. A second
failure raises `StructuredOutputError` (the agent will turn it into an escalation). Routing and the approval card depend on
typed fields, so free text isn't acceptable.

**5. Budgets.** Before every call: is today's total over the daily cap? Is this incident over its budget? After the
call: add the cost to the incident. Limits live in the database, so they survive restarts and show in the console.

**6. A rounding bug the tests caught.** `incidents.cost_usd` had 4 decimal places. A single call costs about $0.0001,
so every charge was rounded and calls under $0.00005 vanished. Migration 003 widens it to 6 decimal places.
*Lesson: check units and precision wherever money is stored.*

**7. Portability details.**
- `litellm.drop_params = True`: providers accept different settings (Gemini 3.x on the native API rejects
  `temperature`); unsupported ones are dropped instead of failing the call.
- **Two Gemini transports:** the native API sends the key as `x-goog-api-key`; the OpenAI-compatible endpoint takes it as
  a Bearer token. The cloud session uses the second, because its network proxy injects keys as Bearer tokens, so the key
  never enters the container. Model names stay `gemini/...` so cost lookups keep working.
- Unknown models (local Ollama) cost $0 instead of crashing the cost calculation.

**8. Tracing.** Following Langfuse's baseline checklist: each call is a `generation` named after the agent step
(`llm.triage`), with the model that actually answered, token usage, cost, tier, prompt version and whether the fallback
was used. Calls for an incident share `session_id = incident_id`, so a run, its pause and its resume read as one story.
Without Langfuse keys tracing is a no-op: it can never break a run.

## Try it
On your laptop (`.env.local` has `GEMINI_API_KEY`; native transport is the default):
```bash
uv run python -m llm.gateway "In one sentence: why roll back instead of restart?"
```
```bash
uv run python -m llm.gateway --tier reasoning "In one sentence: what does p95 latency mean?"
```
```bash
make llm-smoke
```
The last line of each answer shows the model that answered, tokens, cost and latency. If Langfuse keys are in
`.env.local`, look for `llm.cli` traces in your Langfuse project.

**Predict, then change:** set `REASONING_FALLBACK_MODEL=` (empty) and run the reasoning example a few times. Predict what
you'll see when Flash is overloaded. (Answer: after the retries, an `LLMUnavailable` error instead of a slower answer.
That's the failure the fallback exists to absorb.)

## Interview questions you should be able to answer
1. **Why a gateway instead of calling the provider SDK directly?** One place for retries, fallbacks, cost, budgets and
   tracing; agent code never names a model, so switching providers or running a model comparison is configuration.
2. **What happens when the model provider is overloaded?** Retries with backoff on 429 and 503, then the tier's fallback
   model; the result is marked so evals and traces show when it happened. We saw it happen on Gemini's free tier.
3. **How do you get reliable structured output?** JSON mode plus the schema in the prompt, Pydantic validation, one
   retry with the error, then a typed failure the agent handles. Never parse free text with regexes.
4. **How do you control cost?** Per-incident budget and daily cap checked before every call and charged after, stored in
   Postgres; cheap tier for simple steps; cost per incident is an eval metric.
5. **What's a bug you found in this layer?** Spend stored with 4 decimal places when calls cost a hundredth of a cent:
   charges rounded to zero. Found by a budget test, fixed with a migration.
