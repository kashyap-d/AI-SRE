#!/usr/bin/env bash
# End-to-end: build the console, start the replay MCP servers and the API (stub agent), drive it in a browser.
# Needs a migrated database at DATABASE_URL (defaults to the test database) and ports 8101-8102 free.
set -euo pipefail
cd "$(dirname "$0")/.."
export DATABASE_URL="${DATABASE_URL_TEST:-postgresql://oncall:oncall@localhost:5432/oncall_test}"
export DATABASE_SESSION_URL="$DATABASE_URL" APP_MODE=lab AGENT_MODE=stub DEMO_TOKEN=
PORT="${E2E_PORT:-8010}"
pids=()
trap 'kill "${pids[@]}" 2>/dev/null || true' EXIT

(cd web && npm run build >/dev/null)
uv run python -m app.db >/dev/null
for server in telemetry changes; do
  uv run python -m "mcp_servers.$server" >/dev/null 2>&1 &
  pids+=($!)
done
uv run uvicorn app.main:app --port "$PORT" --log-level warning &
pids+=($!)

ready() {
  curl -sf "http://127.0.0.1:$PORT/readyz" >/dev/null &&
    curl -sf -o /dev/null http://127.0.0.1:8101/_lab/scenario -X POST -H 'content-type: application/json' -d '{"scenario":"payment-bad-deploy"}' &&
    curl -sf -o /dev/null http://127.0.0.1:8102/_lab/scenario -X POST -H 'content-type: application/json' -d '{"scenario":"payment-bad-deploy"}'
}
for _ in $(seq 1 60); do ready && break; sleep 0.5; done
ready || { echo "services did not start" >&2; exit 1; }
(cd web && BASE_URL="http://127.0.0.1:$PORT" node e2e/smoke.mjs)
