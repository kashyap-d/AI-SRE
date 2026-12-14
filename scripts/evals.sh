#!/usr/bin/env bash
# Scenario evals end to end: a fresh database with only the curated knowledge base, the replay MCP servers, the API
# with the real LangGraph agent, then every scenario, judged and gated.
#
#   scripts/evals.sh replay   # no model needed: answers come from evals/cassettes (what CI runs)
#   scripts/evals.sh record   # real models (configure them as for `make run`); saves new cassettes
#   scripts/evals.sh off      # real models, nothing saved (model bake-off)
#
# Extra arguments go to evals.run_scenarios, e.g. `scripts/evals.sh record --write-baseline`.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:?usage: scripts/evals.sh replay|record|off [runner args]}"
shift

EVAL_DB="${EVAL_DATABASE_URL:-postgresql://oncall:oncall@localhost:5432/oncall_eval}"
ADMIN_DB="${EVAL_DB%/*}/postgres"
PORT="${EVALS_PORT:-8020}"

export DATABASE_URL="$EVAL_DB" DATABASE_SESSION_URL="$EVAL_DB" LLM_CASSETTE="$MODE"
export APP_MODE=lab AGENT_MODE=langgraph DEMO_TOKEN= INDEX_REPORTS=false VERIFY_INTERVAL_S=0
export MAX_ACTIONS_PER_HOUR=1000 DAILY_SPEND_CAP_USD="${DAILY_SPEND_CAP_USD:-5}"
export TELEMETRY_MCP_URL=http://127.0.0.1:8101/mcp CHANGES_MCP_URL=http://127.0.0.1:8102/mcp
export REMEDIATION_MCP_URL=http://127.0.0.1:8103/mcp

pids=()
trap 'kill "${pids[@]}" 2>/dev/null || true' EXIT

echo "› fresh eval database"
psql -q "$ADMIN_DB" -c "DROP DATABASE IF EXISTS ${EVAL_DB##*/} WITH (FORCE)" -c "CREATE DATABASE ${EVAL_DB##*/}"
uv run python -m app.db >/dev/null
uv run python -m rag.store >/dev/null

echo "› starting replay servers and the API ($MODE)"
for server in telemetry changes remediation; do
  uv run python -m "mcp_servers.$server" >/dev/null 2>&1 &
  pids+=($!)
done
uv run uvicorn app.main:app --port "$PORT" --log-level warning &
pids+=($!)
for _ in $(seq 1 120); do
  curl -sf "http://127.0.0.1:$PORT/readyz" >/dev/null && curl -s -o /dev/null http://127.0.0.1:8103/mcp && break
  sleep 0.5
done

run() { uv run python -m evals.run_scenarios --base-url "http://127.0.0.1:$PORT" --judge --label "$MODE" "$@"; }

if [ "$MODE" = record ]; then
  # Pass 1 calls the model for anything not yet recorded. Pass 2 must reuse every recording (it proves the run is
  # deterministic, or records whatever wasn't) and marks what is used; anything it didn't need is pruned.
  run --no-save >/dev/null
  echo "› second pass: reusing recordings, then pruning unused ones"
  since=$(date +%s)
  sleep 1
  run "$@"
  uv run python -m llm.cassette prune --since "$since"
else
  run "$@"
fi
