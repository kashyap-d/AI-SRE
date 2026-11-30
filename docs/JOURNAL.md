# Build journal: decisions and challenges

A running log of the interesting choices and problems on this project, newest first. It is the raw material for the
"what broke" write-up and for interview stories: each entry says what happened, what we did, and why it matters.

**Format:** *Decision* entries record a choice and its trade-off. *Challenge* entries record something that broke or
surprised us and how it was fixed. Formal architecture decisions live in [ARCHITECTURE.md](ARCHITECTURE.md#decisions);
this file is the story behind them.

---

## 2026-11-30 · Challenge: where can a 16 GB demo run for free?
- **What happened:** the live OpenTelemetry Demo needs about 16 GB of RAM (its containers' memory limits add up to about
  8 GB, plus our services and headroom). The free options are thinner than expected:
  - Oracle Cloud's Always Free ARM tier was reportedly cut in mid-2026 from 4 CPUs / 24 GB to 2 CPUs / 12 GB.
  - GitHub Codespaces' free 120 core-hours a month is only about 30 hours on a 4-core, 16 GB machine.
  - The development laptop is a fanless MacBook Air M1 (8 or 16 GB, ARM), which would throttle under about 25 containers.
  - This cloud coding session has no Docker daemon and is reset regularly.
- **What we did:** build everything up to the model bake-off without the demo. For the live phase: Codespaces for
  development and recording; for the public link, try Oracle's free tier with a **slimmed demo** that keeps only the
  services our scenarios use, falling back to a paid server switched on only when needed, plus a recorded video.
- **Interview angle:** resource budgeting is part of system design; "slim the dependency to what the tests need" is the
  same move as choosing a smaller staging environment.

## 2026-11-30 · Challenge: `.env.local` was not git-ignored
- **What happened:** secrets went into `.env.local` (the common convention), but `.gitignore` only covered `.env`, so
  `git add -A` would have committed the Supabase password and Langfuse secret key.
- **What we did:** ignore every `.env.*` except `.env.example`; settings load `.env` then `.env.local`; a test checks that
  secrets are masked when printed.
- **Interview angle:** secret hygiene fails at the edges (naming conventions, tooling defaults), not in the obvious places.

## 2026-11-30 · Challenge: Supabase exposes new tables through its REST API by default
- **What happened:** Supabase grants its `anon` and `authenticated` roles access to new tables in `public`, so incidents
  and approvals would be readable through the auto-generated REST API with the project's public key.
- **What we did:** a lockdown script runs after every migration and revokes those grants (and default privileges); a test
  proves the revoke holds. The app never uses Supabase's client API.
- **Interview angle:** managed platforms come with convenience defaults that are wrong for your threat model; check grants.

## 2026-11-30 · Challenge: Supabase's pooler breaks cached prepared statements
- **What happened:** the pooled connection (port 6543) runs in transaction mode, so consecutive transactions can land on
  different server connections, and asyncpg's statement cache would fail.
- **What we did:** disable asyncpg's statement cache for the pooled URL; run migrations over the session URL (port 5432).
  The LangGraph checkpointer will need the same treatment (`prepare_threshold=None`).
- **Interview angle:** connection poolers change database semantics; know which mode you are in.

## 2026-11-30 · Challenge: a permission test failed for the wrong reason
- **What happened:** a test expected "permission denied" but got "table does not exist". The test reset recreated the
  `public` schema without the default `USAGE` grant that real Postgres and Supabase have, so the role couldn't even see
  the table name.
- **What we did:** made the test reset match a real database (`GRANT USAGE ON SCHEMA public TO PUBLIC`).
- **Interview angle:** test fixtures must mirror production defaults, or tests pass and fail for reasons that don't exist
  in production.

## 2026-11-30 · Decision: least privilege in the database, not just in code
- **Choice:** one database role per component. The agent's role cannot read the eval answer keys, can append to the
  event log but never edit it, and the remediation server can only mark approvals used, never approve them.
- **Why:** prompts and code paths can be wrong; database grants are enforced regardless and are easy to test.

## 2026-11-30 · Challenge: no Docker in the cloud coding session
- **What happened:** the planned throwaway Postgres container couldn't run: there is no Docker daemon in this environment.
- **What we did:** used the preinstalled Postgres 16 and installed pgvector from apt. CI still uses a Postgres container.
  Side effect: the local database stops whenever the session restarts, so tests skip (with a clear message) until it is
  started again.

## 2026-11-30 · Challenge: the formatter rewrote a generated document
- **What happened:** `ruff format` also formats Python snippets inside Markdown, so it rewrote the generated
  `ARCHITECTURE.md` and put it out of sync with its source.
- **What we did:** excluded `docs/` from ruff and regenerated the file from source.
- **Interview angle:** generated files need to be excluded from tools that modify files.

## 2026-11-30 · Decision: Supabase for Postgres + pgvector
- **Choice:** Supabase hosts the real database; tests use a disposable local Postgres with the same migrations.
- **Why:** free hosted Postgres with pgvector and no server to run; tests stay fast, offline and unable to damage data.

## 2026-11-30 · Decision: Claude writes the code; the owner learns by explaining and changing it
- **Choice:** no hand-written code. Each milestone ships a learning note with interview questions, plus "predict, then
  change" drills and weekly quizzes.
- **Why:** interviews test whether you can explain, defend and modify the system, not who typed it. Building with an AI
  assistant is stated openly.

## 2026-11-30 · Decision: models are chosen by a bake-off, not up front
- **Choice:** develop on Gemini's free tier (local Ollama as an offline fallback); before launch, run every scenario on
  several providers and pick the fast and reasoning tiers from accuracy, safety, cost and latency.
- **Why:** the comparison table is itself evidence of evaluation skill, and the agent only ever asks for a tier.

## 2026-11-30 · Challenge: the repository was renamed mid-build
- **What happened:** `Dholu_Bholu` became `AI-SRE`; GitHub API calls through the session's proxy failed on the old name.
- **What we did:** pointed the remote at the new name, attached the renamed repository to the session, and updated
  references in the docs.

## 2026-11-12 · Decision: the real OpenTelemetry Demo instead of a toy simulator
- **Choice:** run the agent against the OpenTelemetry Demo (13 services, real Prometheus, Jaeger and OpenSearch, about
  20 failure flags), with recorded tool responses for fast CI runs.
- **Why:** reviewers at strong companies discount toy setups; replay keeps CI fast. Found while researching: the demo now
  ships its own shopping-assistant agent with flags that break it, which gives a stretch scenario where the failing
  service is itself an AI agent.

## 2026-11-12 · Decision: hide the faults from the agent
- **Choice:** the agent cannot see feature flags; scenarios plant realistic change events, including decoys, and the
  answer keys sit in a schema the agent's database role cannot read.
- **Why:** otherwise the agent finds every cause by reading the answer, and the evals measure nothing.

## 2026-11-09 · Decision: AI SRE over a personal assistant or research agent
- **Choice:** an on-call incident agent rather than a mail/calendar assistant or a research agent.
- **Why:** it needs every in-demand skill (agents, RAG, MCP, evals, guardrails, human approval), has checkable answers
  for evals, and is less crowded than assistants and "deep research" clones.
