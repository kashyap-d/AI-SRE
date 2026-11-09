# Dholu_Bholu: OnCall Copilot

An AI agent that investigates production alerts the way an on-call SRE would. It searches runbooks and past incident write-ups, queries logs, metrics and deploys through MCP tools, proposes a fix, and **waits for human approval** before acting.

Built to show the skills AI-engineer roles ask for in 2026: agents (LangGraph), RAG (Postgres + pgvector), MCP, evals in CI, LLMOps (Langfuse), guardrails, and a provider-agnostic LLM layer (LiteLLM), shipped with FastAPI + Docker.

See [docs/PLAN.md](docs/PLAN.md) for the research, the use case, why each part of the stack is needed, and the roadmap.
