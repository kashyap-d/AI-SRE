# Common tasks. Run `make help` to list them.
.DEFAULT_GOAL := help
UV ?= uv

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

dev: ## Install dependencies (including dev tools)
	$(UV) sync

run: ## Run the API with auto-reload on :8000
	$(UV) run uvicorn app.main:app --reload --port 8000

fmt: ## Format code and apply safe lint fixes
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

lint: ## Lint, format check and type check
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run mypy app mcp_servers rag evals llm agent

test: ## Run the test suite
	$(UV) run pytest -q

db-up: ## Start a throwaway Postgres + pgvector in Docker (offline tests)
	docker compose up -d --wait db

db-down: ## Stop and delete the local Docker database
	docker compose down -v

mcp: ## Run the telemetry (:8101), changes (:8102) and remediation (:8103) MCP servers; replay unless MCP_BACKEND=live
	$(UV) run python -m mcp_servers.telemetry & $(UV) run python -m mcp_servers.changes & \
	$(UV) run python -m mcp_servers.remediation; wait

ingest: ## Index kb/ (runbooks, incident reports) into the knowledge base
	$(UV) run python -m rag.store

eval-retrieval: ## Measure knowledge-base search on the labelled query set
	$(UV) run python -m evals.retrieval_eval

eval-scenarios: ## Run every scenario end to end through the API and score it (needs `make mcp` and `make run`)
	$(UV) run python -m evals.run_scenarios $(ARGS)

eval-replay: ## CI eval suite: all scenarios on recorded model answers, judged and gated (no model key needed)
	scripts/evals.sh replay --gate --no-save

eval-record: ## Re-record model answers with real models (needed after prompt or agent changes), then gate
	scripts/evals.sh record --gate

eval-live: ## Real models, nothing recorded: for the model bake-off
	scripts/evals.sh off --gate

llm-smoke: ## One real model call through the gateway (needs a model key)
	RUN_LLM_TESTS=1 $(UV) run pytest -q tests/test_llm.py -k real_model

web-dev: ## Console dev server on :5173 with hot reload (proxies the API on :8000)
	cd web && npm install && npm run dev

web-build: ## Typecheck and build the console into web/dist (served by the API at /)
	cd web && npm ci && npm run build

e2e: ## Browser test of the console: stub agent, replayed scenario, approve, resolved
	scripts/e2e.sh

migrate: ## Apply database migrations (DATABASE_SESSION_URL or DATABASE_URL)
	$(UV) run python -m app.db

.PHONY: help dev run fmt lint test db-up db-down migrate mcp ingest eval-retrieval eval-scenarios eval-replay eval-record eval-live llm-smoke web-dev web-build e2e
