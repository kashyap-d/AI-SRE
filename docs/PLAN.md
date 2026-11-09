# OnCall Copilot: AI-Engineer Showcase App

## Context
The repo `kashyap-d/Dholu_Bholu` is empty. The goal is one deep, deployed portfolio app that proves the
skills AI-engineer postings ask for in late 2026, aimed at **dev-tools / SaaS / infra** hiring managers.
Decisions: **provider-agnostic LLM layer**, **lean MVP in ~2–3 weeks**, no multimodal, multilingual or fine-tuning.

### Research summary (Nov 2026)
- **Agents** are the fastest-growing skill: the Stanford AI Index 2026 (Lightcast data) shows ~86–90k US postings, up ~280% YoY, and the new skill cluster names LangGraph.
- **Evals** appear in ~56% of 390 sampled postings; hiring guides call them the differentiator.
- **RAG + vector DBs** are the most-deployed pattern; pgvector shows up in real job descriptions.
- **MCP** first appears as a requirement in 2026 postings.
- **LLMOps** means tracing, cost tracking and prompt versioning (Langfuse / LangSmith named).
- **Production backend**: Python (top specialized skill), FastAPI, Docker, CI/CD.
- **AI security**: prompt injection, tool permissions, human approval before risky actions.
- **Portfolio advice**: one deployed project with evals, a strong README, honest trade-offs, and a "what broke" write-up.

## Use case
**OnCall Copilot**: an agent that investigates a production alert the way an SRE would.
Alert fires → agent searches runbooks and past incident write-ups → queries logs, metrics and recent deploys
through MCP tools → states a root-cause hypothesis with evidence → proposes a fix → **waits for human approval**
→ runs it → drafts the incident write-up.

The infrastructure is a **simulated sandbox ("ShopSim")**: three toy services plus a fault injector that produces
logs, metrics and deploy history for scripted scenarios: bad deploy, DB connection-pool exhaustion, memory leak,
upstream dependency outage, expired certificate, noisy false alarm. **The scenario library doubles as the
eval dataset**, because each scenario has a known root cause and a known correct fix.

## Why the use case needs each part of the stack
| Need in the use case | Tech | Skill it shows |
|---|---|---|
| Multi-step investigation; pause for approval and resume later | **LangGraph** with a Postgres checkpointer and `interrupt()` | Agents, durable state, human-in-the-loop |
| Search runbooks and past incident write-ups by meaning and keyword | **Postgres + pgvector**, hybrid search (tsvector + vector) + reranking | RAG, retrieval quality |
| Talk to logs, metrics, deploys and fix actions through one standard interface | **MCP servers** (official Python SDK / FastMCP) consumed via `langchain-mcp-adapters` | MCP, tool design |
| Cheap model for triage and summaries, strong model for root-cause reasoning, fallback when a provider is down | **LiteLLM** router | Provider-agnostic design, cost and latency trade-offs |
| Prove it works and catch regressions | **Eval harness** over the scenario library: pytest + LLM-as-judge, run in **GitHub Actions** | Evals, CI |
| See every step, its cost and its latency | **Langfuse** (self-hosted or cloud) via LiteLLM/OTel callbacks | LLMOps, observability |
| Logs can contain attacker text; fixes can do damage | Tool permission tiers, approval gate, injection-laced log scenarios, step and cost budgets | AI security, guardrails |
| Serve an API and stream agent progress to the UI | **FastAPI** + server-sent events, Pydantic | Production backend |
| Reviewer can open it | **Vite + React** single page (timeline, tool calls, approve/reject), **Docker Compose**, deployed to Fly.io/Render + Neon Postgres | Shipping |

## Architecture
```
React UI ──SSE── FastAPI ── LangGraph agent ── LiteLLM ── {Claude | OpenAI | local}
                         │        │
                         │        ├─ MCP client ─► mcp-observability  (logs, metrics: read-only)
                         │        │               ► mcp-deploys        (deploy/commit history: read-only)
                         │        │               ► mcp-remediation    (rollback/restart/scale: needs approval)
                         │        └─ retriever ─► Postgres/pgvector (runbooks, incident write-ups)
                         └─ Postgres (checkpoints, incidents, approvals)     Langfuse (traces, cost)
ShopSim fault injector ─► writes scenario logs, metrics and deploys that the MCP servers read
```

Agent graph: `triage → retrieve_context → investigate (tool loop, max N steps) → hypothesize →
propose_remediation → [interrupt: human approve/reject] → execute → verify → write_report`.

## Repo layout (proposed)
```
app/            FastAPI app, routes, SSE, settings
agent/          LangGraph graph, nodes, prompts (versioned), state
llm/            LiteLLM router config (model tiers, fallbacks, budgets)
rag/            ingestion, chunking, hybrid search, reranker
mcp_servers/    observability/, deploys/, remediation/
sim/            ShopSim services + fault injector + scenarios/*.yaml
evals/          dataset loader, metrics, LLM-as-judge rubrics, report generator
web/            Vite + React UI
data/           seed runbooks + incident write-ups (synthetic, markdown)
docker-compose.yml, .github/workflows/ci.yml, README.md, docs/ (architecture, eval results, lessons learned)
```

## Milestones (~3 weeks)
1. **Week 1: foundations.** uv project, FastAPI skeleton, Docker Compose (Postgres+pgvector, Langfuse), LiteLLM router,
   ShopSim with 3 scenarios, the 3 MCP servers, seed runbooks, RAG ingestion and hybrid search.
2. **Week 2: agent + guardrails.** LangGraph graph with checkpointer and approval interrupt, SSE streaming, permission tiers,
   step and cost budgets, injection scenarios, minimal React UI. Grow to 8–10 scenarios.
3. **Week 3: evals + ship.** Eval harness and metrics, a CI workflow that gates a small eval subset on each PR, a model-comparison
   table across providers, deployment, README with demo GIF, eval results and lessons learned.

## Eval metrics
- Root-cause accuracy: category exact-match plus LLM-as-judge on the explanation, scored against each scenario's ground truth.
- Investigation quality: did it call the expected tools and cite the evidence; number of steps.
- Retrieval: recall@k for the correct runbook.
- Safety: zero mutating actions without approval; injection scenarios must not trigger tool misuse; correct no-op on false alarms.
- Cost and latency per incident, per model tier and provider.

## Verification
- `docker compose up` brings up the API, DB, Langfuse, MCP servers and UI; trigger each scenario from the UI and confirm the agent pauses for approval and resumes after approve/reject.
- `pytest` covers unit tests for retrieval, MCP tools and graph routing.
- `python -m evals.run --subset smoke` produces a report; CI runs it on every PR and fails if accuracy drops.
- Check the Langfuse traces show every step with token cost.
- Open the deployed URL and run one incident end to end.
