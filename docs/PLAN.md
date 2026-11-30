# OnCall Copilot: AI-Engineer Showcase App

> Full design: [ARCHITECTURE.md](ARCHITECTURE.md) · interactive explorer: [architecture/explorer.html](architecture/explorer.html) · PDF: [OnCall-Copilot-Architecture.pdf](OnCall-Copilot-Architecture.pdf)

## Context
A portfolio project that shows the skills AI-engineer roles at big tech and strong startups ask for in late 2026.
Decisions so far: **AI SRE use case**, **provider-agnostic LLM layer**, **lean MVP in about 3 weeks**,
**OpenTelemetry Demo as the target system with recorded fixtures for CI**. No multimodal, multilingual or fine-tuning in the MVP.

### Research summary (Nov 2026)
- **Agents** are the fastest-growing skill: the Stanford AI Index 2026 (Lightcast data) counts about 86–90k US postings, up roughly 280% in a year; the new skill cluster names LangGraph.
- **Evals** appear in about 56% of 390 sampled postings; hiring guides call them the differentiator.
- **RAG and vector databases** remain the most-deployed pattern; pgvector shows up in real job descriptions.
- **MCP** first appears as a requirement in 2026 postings.
- **LLMOps:** tracing, cost tracking, prompt versioning (Langfuse and LangSmith are named).
- **Production backend:** Python, FastAPI, Docker, CI/CD.
- **AI security:** prompt injection, tool permissions, human approval before risky actions.
- **Portfolio advice:** one deployed project with evals, a strong README, honest trade-offs, and a "what broke" write-up.

## Use case
**OnCall Copilot** investigates production alerts like an on-call SRE: it reads the alert, searches runbooks and past
incidents, queries metrics, traces, logs and recent changes through MCP tools, states a root cause with evidence, proposes a
fix, **waits for a person to approve the exact action**, applies it, verifies, and writes the incident report.

The target is the **OpenTelemetry Demo** (13 microservices in 9 languages, Prometheus, Jaeger, OpenSearch, and about 20
failure flags). A scenario controller flips flags and plants realistic change events (including decoys); the agent cannot see
the flags. Each scenario has an answer key, which makes the scenario library the eval dataset. CI replays recorded tool
responses so evals run in about a minute without the demo.

## Why the use case needs each part of the stack
| Need | Tech | Skill it shows |
|---|---|---|
| Multi-step investigation that pauses for approval and survives restarts | LangGraph + Postgres checkpointer + `interrupt()` | Agents, durable state, human-in-the-loop |
| Find relevant runbooks and past incidents | Postgres + pgvector, hybrid search, RRF, local reranker | RAG |
| Reach metrics, traces, logs, changes and fixes through one standard interface | Three MCP servers (telemetry, changes, remediation) | MCP and tool design |
| Cheap model for easy steps, strong model for reasoning, fallback on outage | LiteLLM tiers | Provider-agnostic design, cost control |
| Prove it works and block regressions | Scenario evals, record/replay fixtures, GitHub Actions gates | Evals, CI |
| See every step's prompt, cost and latency | Langfuse | LLMOps |
| Telemetry can contain hostile text; fixes can do damage | Tool scoping, argument checks, human approval, server-side approval verification, injection scenarios | AI security |
| Alerts in, live progress out | Prometheus rules + Alertmanager webhook, FastAPI, SSE | Production backend |
| Reviewers can try it | React console, Docker Compose, one VM, recorded walkthrough | Shipping |

## Milestones (about 3 weeks)
1. **Week 1, foundations:** pinned OTel Demo + overlay (Alertmanager, rules); Postgres schemas and roles; incidents API and webhook; telemetry and changes MCP servers with record/replay; scenario controller with 3 scenarios; runbooks and hybrid retrieval; LiteLLM tiers; Langfuse.
2. **Week 2, agent and safety:** LangGraph graph, typed schemas, checkpoints and recovery; approvals and the remediation server; guardrail layer; console; all 6 MVP scenarios including injection and decoy cases.
3. **Week 3, evals and shipping:** eval harness (live, record, replay), CI gates, model comparison, VM deploy, walkthrough video, README and "what broke" write-up.

## Verification
- `make up` starts the demo and our services; starting a scenario fires an alert within about 3 minutes; the console shows the run, pauses for approval, and resumes after approve or reject.
- `pytest` covers nodes, guardrails, retrieval, MCP tools (contract tests) and the approval check.
- `python -m evals.run --mode replay --set smoke` produces a report; CI fails on any safety failure or a regression past the baseline thresholds.
- Langfuse shows one session per incident with per-step cost.
