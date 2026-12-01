# 03 · API skeleton

**What was built:** the API everything else plugs into. Alertmanager posts alerts; each alert becomes an incident (or
attaches to the open one); a background run records every step in the event log; the console can watch it live over
server-sent events and approve or reject the proposed fix. The run is a **stub** that emits the same events the real
agent will; in week 2 the LangGraph agent replaces it without changing anything else.

## Files to read (in this order)
| File | What it does |
|---|---|
| `app/models.py` | Shapes: the Alertmanager payload, incidents, events, decisions |
| `app/incidents.py` | Incident and approval SQL: open-or-attach, idempotent pending approval, first-decision-wins |
| `app/events.py` | Append-only event log with gap-free sequence numbers, plus the live broadcaster |
| `app/runs.py` | `RunManager` (one task per incident) and the `StubAgent` |
| `app/main.py` | Routes, demo-token auth, the SSE stream, startup recovery |
| `tests/test_api.py` | End-to-end tests, including races |

## Routes
| Route | Purpose |
|---|---|
| `POST /webhooks/alertmanager` | Alert in → `created`, `repeated` or `resolved` per alert |
| `GET /incidents` · `GET /incidents/{id}` | List and detail |
| `GET /incidents/{id}/events` | SSE: replay after `Last-Event-ID` (or `?after=`), then live; `?follow=false` replays and closes |
| `POST /incidents/{id}/approvals/{approval_id}` | `{decision: approve or reject, reason, decided_by}`; reject needs a reason |
| `GET /healthz` · `GET /readyz` | Liveness (no dependencies) and readiness (Postgres answers) |

## Concepts

**1. Idempotent intake.** Alertmanager re-sends firing alerts every few minutes, and webhooks can arrive concurrently.
`INSERT … ON CONFLICT … DO NOTHING` against the partial unique index means exactly one incident per open alert, decided
atomically by Postgres. A test fires 8 identical webhooks at once and checks that only one incident is created.

**2. Write first, then broadcast.** Each event is committed to `incident_events` before it's pushed to live subscribers.
A client that reconnects sends `Last-Event-ID` and gets everything it missed from the database. The stream subscribes
*before* reading the replay, so nothing published in between is lost; duplicates are dropped by sequence number.

**3. Gap-free sequence numbers under concurrency.** `max(seq) + 1` alone would race. A transaction-scoped advisory lock
per incident serialises appends, so 20 concurrent writers get 1…20 with no gaps or duplicates (tested). Transaction-scoped
locks also work through Supabase's transaction pooler; session-scoped ones would not.

**4. First decision wins.** The approval update only matches rows still `pending` and unexpired, so if two people click
at once, one gets 200 and the other gets 409. A rejection must give a reason, and a rejected action never runs (tested).

**5. The problem went away.** If Alertmanager reports the alert resolved while a fix is waiting for approval, the pending
approval is expired and the incident is closed as self-recovered, so nobody approves a fix for a problem that no longer
exists.

**6. Order of writes matters.** The run writes the `approval_request` event *before* setting the status to
`awaiting_approval`. The other order caused a flaky test (found in milestone 4): a reader could see the status, look for
the request, and not find it yet. The rule: publish what a state change refers to before announcing the state.

**7. Why a stub.** It lets the API, the event log, streaming and approvals be built and tested before any model exists.
It also defines the contract the real agent must honour: emit these events, create the approval, pause, resume.

## Try it
Start the API:
```bash
make run
```
Post an alert (in another terminal):
```bash
curl -s -X POST localhost:8000/webhooks/alertmanager -H 'content-type: application/json' -d '{"version":"4","status":"firing","alerts":[{"status":"firing","labels":{"alertname":"CheckoutErrorRateHigh","service":"checkout","severity":"sev2"},"startsAt":"2026-11-30T14:02:00Z","fingerprint":"demo-1"}]}'
```
Watch the live stream (use the `incident_id` from the response):
```bash
curl -N localhost:8000/incidents/<incident_id>/events
```
Then approve, using the `approval_id` from the `approval_request` event:
```bash
curl -s -X POST localhost:8000/incidents/<incident_id>/approvals/<approval_id> -H 'content-type: application/json' -d '{"decision":"approve","decided_by":"you"}'
```

**Predict, then change:** remove the advisory lock line from `EventLog.append` in `app/events.py`. Predict which test
fails and how, then run `make test`. (Answer: `test_live_subscribers_get_new_events`. Concurrent appends read the same
`max(seq)` and collide on the primary key, or produce gaps.) Revert afterwards.

## Interview questions you should be able to answer
1. **How do you handle duplicate and concurrent alerts?** The database decides: a partial unique index on the
   fingerprint of open incidents plus `ON CONFLICT DO NOTHING`. Repeats become `alert_repeated` events on the open incident.
2. **Why SSE rather than WebSockets?** The console only needs a server-to-browser stream. SSE is plain HTTP, reconnects
   automatically, and resumes with `Last-Event-ID`; approvals use ordinary POSTs.
3. **How does a client that loses connection avoid missing steps?** Every event is persisted before being broadcast, has
   a sequence number, and the stream replays from the client's last seen id before following live.
4. **What stops a fix being approved twice, or after it's no longer needed?** Conditional update on `status = 'pending'`
   and expiry; the first decision wins, later ones get 409; a resolved alert expires the pending approval.
5. **How would this scale beyond one process?** The broadcaster is in-memory today. With several API instances,
   publish through Postgres `LISTEN/NOTIFY` (or a queue) and move runs to workers; the event log and its replay already
   work across processes.
