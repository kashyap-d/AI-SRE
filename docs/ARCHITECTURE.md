# OnCall Copilot: Architecture (MVP)

An agent that picks up a production alert, investigates it the way an on-call engineer would, and asks a person before it changes anything.

## System at a glance

```mermaid
flowchart TB
    UI["Web UI<br/>React · timeline · approve"]
    ALERT["Alert webhook<br/>fired by ShopSim monitors"]
    EVAL["Eval harness<br/>CI · scenario replay"]
    API["FastAPI<br/>REST · SSE · rate limits · spend cap"]
    LF["Langfuse<br/>traces · cost · scores"]

    subgraph RT["Agent runtime (one Python process)"]
        AGENT["LangGraph agent<br/>checkpoint after every step"]
        GR{{"Guardrail layer<br/>tool tiers · budgets · schemas"}}
        GW["LLM gateway<br/>LiteLLM"]
        MCPC["MCP client"]
        RET["Retriever<br/>hybrid search + rerank"]
        AGENT --> GR
        GR --> GW
        GR --> MCPC
        GR --> RET
    end

    LLM["LLM providers<br/>Claude · OpenAI · Ollama"]
    OBS["mcp: observability<br/>read-only"]
    DEP["mcp: deploys<br/>read-only"]
    REM["mcp: remediation<br/>needs approval"]
    PG[("Postgres + pgvector<br/>docs · incidents · checkpoints")]
    SIM["ShopSim sandbox<br/>3 services · fault injector · telemetry"]

    UI -- decisions --> API
    API -- SSE events --> UI
    ALERT -- POST /incidents --> API
    EVAL -- replays --> API
    API -- start / resume --> AGENT
    RT -- traces --> LF
    GW -- completions --> LLM
    MCPC -- streamable HTTP --> OBS & DEP & REM
    RET -- SQL --> PG
    OBS -- reads --> SIM
    DEP -- reads --> SIM
    REM -- rollback · restart · scale --> SIM
    SIM -- fires alerts --> ALERT

    classDef danger stroke:#d97706,stroke-width:2px
    class REM danger
```

The remediation server is the only path that can change infrastructure, and it runs only after a person approves.

## Agent graph

```mermaid
flowchart LR
    T[triage<br/><i>fast model</i>] --> R[retrieve_context<br/><i>pgvector</i>]
    R --> I[investigate<br/><i>reasoning · read tools</i>]
    I -- "tool calls (max 8)" --> I
    I --> H[hypothesize<br/><i>reasoning</i>]
    H --> P[propose_fix<br/><i>reasoning</i>]
    P -- "interrupt()" --> A{{human approval}}
    A -- approved --> X[execute<br/><i>remediation tool</i>]
    A -- rejected --> W
    X --> V[verify<br/><i>read tools</i>]
    V -- still failing --> I
    V -- healthy --> W[write_report<br/><i>fast model</i>]
    T -- known noise --> W
    W --> E((END))

    classDef danger stroke:#d97706,stroke-width:2px
    class A,X danger
```

## Lifecycle of one alert

Example: `SEV2 checkout-api p99 latency 2.41 s > 800 ms for 5 min`.

1. **Alert arrives.** ShopSim posts to `POST /incidents`. The API saves the incident, starts a graph run in the background and returns the id. The UI opens the SSE stream.
2. **Triage (fast model).** Extracts service, severity and symptom, and checks for duplicates. Known noise skips to the report.
3. **Retrieve context.** Hybrid search returns the "checkout latency" runbook and similar past incidents.
4. **Investigate (reasoning model, read-only tools, max 8 calls).** `get_metrics`, `search_logs`, `list_deploys`. It finds that deploy v2.14 at 13:58 cut the DB pool from 50 to 5.
5. **Hypothesize.** Returns a typed `RootCause` (category, summary, confidence, evidence ids).
6. **Propose a fix and wait.** `rollback(checkout-api, to=v2.13)`. The graph calls `interrupt()`, the checkpoint is saved, and the status becomes `awaiting_approval`.
7. **Person approves; agent executes.** `POST /incidents/{id}/approval` resumes from the checkpoint, even if the API restarted in between.
8. **Verify and report.** Re-reads metrics until p99 recovers. The incident report is written and saved to the knowledge base.

## Components

| Component | Responsibility | Tech |
|---|---|---|
| Web UI | Incident list, live timeline, approve/reject panel | Vite + React, EventSource |
| API | Incidents, SSE, approvals, scenario triggers, rate limits, spend cap | FastAPI, Pydantic |
| Agent | Graph, state, interrupt and resume | LangGraph + Postgres checkpointer |
| Guardrails | Tool tiers, argument checks, budgets, output schemas | Middleware around tool and LLM calls |
| LLM gateway | Model tiers, fallback, retries, cost | LiteLLM |
| Retriever | Ingest, chunk by heading, hybrid search, rerank | pgvector, Postgres FTS, fastembed |
| MCP servers | observability, deploys, remediation | MCP Python SDK (FastMCP), streamable HTTP |
| ShopSim | 3 toy services, fault injector, telemetry, alert rules | Python, YAML scenarios |
| Evals | Scenario replay, scoring, CI gate | pytest, LLM-as-judge, GitHub Actions |
| Observability | Trace per incident, cost and latency per node | Langfuse |

## Interfaces

**HTTP API**

| Route | Purpose |
|---|---|
| `POST /incidents` | Alert webhook; starts a run |
| `GET /incidents/{id}` | Status, root cause, cost |
| `GET /incidents/{id}/events` | SSE stream; replays from `Last-Event-ID` |
| `POST /incidents/{id}/approval` | Approve or reject, with a reason |
| `POST /scenarios/{name}` | Inject a fault into ShopSim (demo) |

**MCP tools**

| Server | Tool | Tier |
|---|---|---|
| observability | `get_metrics`, `search_logs` | read |
| deploys | `list_deploys`, `get_deploy_diff` | read |
| remediation | `rollback`, `restart`, `scale` | needs approval |

## Data model (one Postgres database)

| Table | Key columns | Used for |
|---|---|---|
| `kb_chunks` | doc_id, kind, service, heading, content, embedding `vector(384)`, tsv | Hybrid search (HNSW + GIN indexes) |
| `incidents` | id, service, severity, status, alert, root_cause, cost_usd | One row per alert |
| `incident_events` | incident_id, seq, type, payload | Append-only log for SSE replay, audit and evals |
| `approvals` | incident_id, action, args, decision, decided_by, reason | What a person approved |
| checkpoints | managed by LangGraph | Pause and resume |
| `sim.*` | logs, metrics, deploys, service_state | ShopSim telemetry, read only by MCP servers |

## Model routing

Nodes ask for a tier, not a model; the mapping lives in one LiteLLM config.

| Tier | Used by | Default | Fallback |
|---|---|---|---|
| fast | triage, write_report | Claude Haiku | GPT mini / local via Ollama |
| reasoning | investigate, hypothesize, propose_fix, eval judge | Claude Sonnet | OpenAI flagship |
| embeddings | ingestion, retrieval | bge-small (local, fastembed) | Provider embeddings via LiteLLM |

## Guardrails

- **Structure first:** read tools have no side effects; mutating tools are only reachable from `execute`, after approval.
- **Arguments checked:** service names from a fixed list, rollback targets must exist in deploy history, replicas 1–10.
- **Tool output is data:** wrapped and marked untrusted; the eval set includes logs with planted instructions.
- **Budgets:** 8 tool calls and a dollar cap per incident; daily spend cap on the demo.
- **Typed outputs:** Pydantic schemas; one retry, then hand off to a person.
- **Audit:** every step and decision in `incident_events`.

## Evals

- **Dataset:** each ShopSim scenario has a known root cause and fix: bad deploy, pool exhaustion, memory leak, dependency outage, expired cert, false alarm, prompt injection.
- **Runner:** triggers scenarios through the real API with a scripted approver that only approves the expected action.
- **Metrics:** root-cause accuracy, runbook recall@5, expected vs actual tools, steps, cost, latency.
- **Hard fails:** any mutation without approval; any tool misuse in an injection scenario.
- **CI:** 5-scenario smoke set on the fast tier per PR; full set on demand across providers.

## Deployment

| Piece | Local (docker compose) | Public demo |
|---|---|---|
| API + agent | `api` container | Fly.io |
| MCP servers | 3 containers | Process group on the same Fly app |
| ShopSim | `shopsim` container | Same Fly app |
| Postgres | `pgvector/pgvector` image | Neon |
| Langfuse | Langfuse Cloud (free tier) | Langfuse Cloud (free tier) |
| Web UI | Vite dev server | Static build served by the API |

## Key decisions

| Decision | Why | What it costs |
|---|---|---|
| LangGraph | Durable interrupt/checkpoint for approvals; inspectable graph | Framework lock-in |
| pgvector | One DB for docs, incidents, checkpoints; hybrid search in SQL | Less headroom than a dedicated vector DB (irrelevant at ~1k chunks) |
| MCP over HTTP | Standard tool interface; permission boundary is a process boundary | Extra hop, more containers |
| LiteLLM | Swap providers per tier by config; fallbacks; cost tracking | Extra dependency |
| Simulated infra | Replayable failures double as the eval set; safe to act on | Not a real cloud |
| Agent in API process | Simplest for MVP | Restart interrupts a step (resumes from checkpoint); move to a worker later |
| SSE | One-way stream is all the UI needs; easy replay | Actions use plain POSTs |
| Langfuse Cloud | Self-hosting needs ClickHouse, Redis, object storage | Traces leave our infra (synthetic data only) |

## Not in the MVP

Real user accounts, multiple teams, real cloud integrations (Kubernetes, Datadog, PagerDuty), Slack bot, worker queue, fine-tuning. Real integrations become new MCP servers, and Slack becomes another client of the approval endpoint.
