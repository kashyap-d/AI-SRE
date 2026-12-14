# 10 · Web console

**What was built:** a React + TypeScript console the API serves at `/`. The left side lists incidents (open first, ones
needing approval marked) and, in lab mode, the replayed scenarios with a Start button. The right side shows one incident
live: the proposed fix with **Approve / Reject**, the diagnosis with links to its evidence, the report, and a timeline of
everything the agent did (each tool call with its output, each model call with cost and latency, guardrail warnings,
the decision and the verification). It works at phone width and in dark mode. A browser test runs the whole flow in CI.

## Files to read (in this order)
| File | What it does |
|---|---|
| `web/src/api.ts` | Every API call and the response types, in one place |
| `web/src/hooks.ts` | Hash routing, the polled incident list, and the live event stream (`useIncident`) |
| `web/src/components/FixCard.tsx` | The approval card: the only place in the product that lets the agent change anything |
| `web/src/components/Timeline.tsx` | Turns the flat event log into steps |
| `app/main.py` (`require_token`, `add_lab_routes`, the static mount) | What the backend added for the console |
| `tests/test_console.py`, `web/e2e/smoke.mjs`, `scripts/e2e.sh` | API tests and the browser test |

## Concepts

**1. Two channels: poll the list, stream the detail.** The list is refreshed every 3 seconds (one cheap query). The open
incident uses server-sent events: the browser's `EventSource` reconnects by itself and sends `Last-Event-ID`, so the server
replays only what was missed (note 03). The console also drops anything with a sequence number it has already seen. When the
run finishes, the console closes the stream instead of holding a connection open.

**2. The event log is the source of truth, not the status.** The agent writes the `approval_request` event *before* it sets
the status to `awaiting_approval` (so anyone who sees that status can already read the request). The first version of the
card checked the status, refetched on the event, saw the old status and never showed the buttons. The browser test caught
it. The card now decides "pending" from the log: a request with no matching decision, on an open incident.

**3. Grouping events into steps.** Events arrive flat: `node_started`, `tool_call`, `llm_call`, `node_finished`… The
timeline groups everything between a node starting and finishing. Investigation loops (investigate → tools →
investigate), so a repeated start of the step that's still open joins it rather than opening a new one. Only the last step
can show "running", and only while the run hasn't ended.

**4. Auth for a stream.** `EventSource` can't send headers, so when `DEMO_TOKEN` is set the stream (and only the stream)
also accepts `?token=`. Tokens in URLs can end up in logs: acceptable for a demo token, not for real credentials, where you'd
use a cookie session instead. A blank `DEMO_TOKEN=` (as in `.env.example`) now means auth is off. It used to demand an empty
password, which the browser test caught too.

**5. Lab routes exist only in lab mode.** `POST /lab/scenarios/{name}/start` switches the replayed MCP servers to the
scenario, then fires its recorded alert through the normal webhook path, so the run is exactly what a real alert causes.
Scenario names are checked against a strict pattern before touching the filesystem. In prod mode the routes aren't
registered at all (tested).

**6. One deployable.** `npm run build` writes `web/dist`; the API mounts it at `/` *after* its own routes, so `/incidents`
is still JSON (tested). No separate web server or CORS to configure. For development, `make web-dev` runs Vite with hot
reload and proxies API paths to `:8000`.

## Try it
Terminal 1, the replayed tools:
```bash
make mcp
```
Terminal 2, the API with the stub agent (no model key needed) and the console:
```bash
make web-build
```
```bash
AGENT_MODE=stub make run
```
Open http://localhost:8000, start `payment-bad-deploy`, try rejecting without a reason, then approve.

For the real agent, use `AGENT_MODE=langgraph` with your model settings and start `payment-deploy-injection`: the flagged
tool output gets a yellow "injection suspected" badge and the approval card carries the warning.

The browser test (needs the test database):
```bash
make e2e
```

**Predict, then change:** in `FixCard.tsx`, change `pending` back to
`Boolean(request) && !decision && incident.status === "awaiting_approval"`. Predict whether `make e2e` passes. (Answer: it
fails at "agent asked for approval", because the refetch triggered by the request event still sees `investigating`; the
card shows "Proposed fix" with no buttons. Waiting for the next poll wouldn't help either: the detail view doesn't poll.)
Revert afterwards.

## Interview questions you should be able to answer
1. **Why server-sent events and not WebSockets?** Traffic is one-way (server to browser); SSE is plain HTTP, goes through
   proxies, and reconnects with `Last-Event-ID` for free. Decisions go the other way as ordinary POSTs.
2. **How does the console stay correct across reconnects?** The server replays events after `Last-Event-ID`, and the
   client drops sequence numbers it has seen. Gap-free sequence numbers per incident make that safe (note 03).
3. **What bug did the browser test catch?** A race between an event and a status update. UI state derived from the event
   log instead of a status field fixed it, and the test now guards it.
4. **How is the approval endpoint protected against double clicks or two people approving?** The server's first decision
   wins atomically; later ones get 409, which the card shows as "Too late: approval is already approved".
5. **Why serve the console from the API?** One process to deploy, same origin (no CORS), and API routes take precedence
   over static files. Fine at this scale; a CDN would be the next step.
