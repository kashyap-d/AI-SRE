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
	$(UV) run mypy app

test: ## Run the test suite
	$(UV) run pytest -q

db-up: ## Start a throwaway Postgres + pgvector in Docker (offline tests)
	docker compose up -d --wait db

db-down: ## Stop and delete the local Docker database
	docker compose down -v

migrate: ## Apply database migrations (DATABASE_SESSION_URL or DATABASE_URL)
	$(UV) run python -m app.db

.PHONY: help dev run fmt lint test db-up db-down migrate
