# AI-SRE: OnCall Copilot

An AI agent that investigates production alerts the way an on-call SRE would. It searches runbooks and past incidents, queries metrics, traces, logs and recent changes through MCP tools, explains the most likely cause with evidence, proposes a fix, and **waits for a person to approve the exact action** before changing anything. It runs against the [OpenTelemetry Demo](https://github.com/open-telemetry/opentelemetry-demo), a realistic 13-service shop with switchable failures.

Built to show the skills AI-engineer roles ask for in 2026: agents (LangGraph), RAG (Postgres + pgvector), MCP, evals in CI, LLMOps (Langfuse), guardrails, and a provider-agnostic LLM layer (LiteLLM), shipped with FastAPI and Docker.

## Design docs
- [docs/PLAN.md](docs/PLAN.md): research, use case, why each part of the stack is needed, milestones
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): full architecture with diagrams, components, decisions, scenarios and primers
- [docs/architecture/explorer.html](docs/architecture/explorer.html): interactive version (download and open in a browser)
- [docs/OnCall-Copilot-Architecture.pdf](docs/OnCall-Copilot-Architecture.pdf): PDF for sharing
- [docs/JOURNAL.md](docs/JOURNAL.md): decisions and challenges along the way
- [docs/learn/](docs/learn/): a learning note per milestone, with interview questions

The explorer, the Markdown doc and the PDF are generated from one source in `docs/architecture/src/`:

```bash
node docs/architecture/build.mjs
```

```bash
node docs/architecture/pdf.mjs
```

The PDF step needs Playwright with Chromium installed.
