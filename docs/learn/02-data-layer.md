# 02 · Data layer

**What was built:** the database the whole system stands on: tables for incidents, the event log, approvals, the
knowledge base, the change log and the eval answer keys; one database role per component with only the permissions it
needs; a small migration runner; and tests that prove the permissions hold.

## Files to read (in this order)
| File | What it does |
|---|---|
| `migrations/001_core.sql` | Schemas `public`, `changes`, `lab`; all tables and indexes |
| `migrations/002_roles.sql` | One role per component and exactly what each may do |
| `migrations/always/lockdown.sql` | Removes Supabase's public API roles from our tables, on every migrate |
| `app/db.py` | Connection pool (Supabase-pooler safe) and the migration runner (`make migrate`) |
| `tests/conftest.py` | Builds a fresh, migrated test database; rolls back each test |
| `tests/test_db.py` | The permission and invariant tests |

## Concepts

**1. Three schemas as trust zones.** `public` holds what the app owns (incidents, events, approvals, knowledge base).
`changes` holds the change log the agent may read through its MCP tool. `lab` holds the answer keys and the
change-to-flag mapping, which the agent must never see, or the evals would be meaningless.

**2. Least privilege, one role per component.** Each part of the system gets a database role that can do its job and
nothing else. Examples the tests prove:
- `copilot_api` (the API and agent) can **append** events but never update or delete them, so the log is trustworthy.
- `copilot_api` cannot read `lab` or `changes` at all.
- `mcp_remediation` can mark an approval **used** but cannot approve anything (column-level `GRANT UPDATE (used_at)`).
- `eval_harness` can read answer keys; nothing else that runs the agent can.

Even if a bug or a prompt injection made the agent try to read the answer key, the database would refuse.

**3. Invariants in the schema, not in code.** Two partial unique indexes enforce rules no matter which code path runs:
- `one_open_incident_per_alert`: an alert that keeps firing attaches to the open incident instead of creating duplicates;
  once resolved, the same alert later becomes a new incident.
- `one_pending_approval_per_incident`: there is never more than one decision waiting per incident.

**4. Migrations.** Numbered SQL files run in order, each in its own transaction, and are recorded in
`schema_migrations`, so running `make migrate` twice is safe. Files in `migrations/always/` run every time.

**5. Supabase specifics.**
- *Pooler and prepared statements:* the pooled URL (port 6543) runs in transaction mode: each transaction may land on a
  different server connection, so cached prepared statements break. `app/db.py` turns asyncpg's statement cache off for
  that port. Migrations use the session URL (port 5432).
- *REST API exposure:* Supabase automatically grants its `anon` and `authenticated` roles access to new tables in
  `public`, so anyone with your project's public key could read incidents through Supabase's REST API. The lockdown step
  revokes that after every migration, and a test proves it.
- *Passwords never live in migrations:* roles are `NOLOGIN`. On each deployment you create a login user per component
  and make it a member of the role (see "Connecting as a component" below).

## Try it
```bash
make migrate
```
```bash
make test
```

**Predict, then change:** in `migrations/002_roles.sql`, add `UPDATE` to `copilot_api`'s grant on `incident_events`.
Predict which test fails and why, then run `make test` on a fresh test database. (Answer:
`test_api_role_appends_events_but_cannot_rewrite_them`, because the event log would no longer be append-only for the agent.)
Revert the change afterwards.

**Break it:** drop the `one_open_incident_per_alert` index in a scratch database, then insert the same fingerprint twice.
That is the duplicate-incident bug the index prevents.

## Connecting as a component (when we deploy to Supabase)
Run once per environment in the Supabase SQL editor, with a strong generated password per user:
```sql
CREATE ROLE copilot_api_login LOGIN PASSWORD '<generated>' IN ROLE copilot_api;
ALTER ROLE copilot_api_login SET role = 'copilot_api';
```
Through Supabase's pooler the username takes the form `copilot_api_login.<project-ref>`. We do this together at the first
deployment; until then everything runs on the local database.

## Interview questions you should be able to answer
1. **How do you stop the agent from reading the eval answer keys?** They live in a separate schema, and the agent's
   database role has no privileges on it. It's enforced by Postgres, tested, and independent of prompts or code paths.
2. **Why put the dedupe rule in a partial unique index instead of application code?** Concurrent webhooks can race past
   a check-then-insert in code; the index makes the database reject the second insert atomically. It's partial so a
   resolved incident doesn't block the same alert from opening a new one later.
3. **Why is the event log append-only, and how is that enforced?** It's the audit trail and the eval input, so it must
   not be rewritten. The API role has `INSERT` and `SELECT` only; a test proves `UPDATE` and `DELETE` fail.
4. **What breaks when you use Supabase's transaction pooler with asyncpg, and what did you do?** Prepared statements
   are per server connection, and transaction pooling moves you between connections, so cached statements fail. We set
   `statement_cache_size=0` on the pooled URL and run migrations over the session URL.
5. **What's a security gotcha with Supabase specifically?** Default grants expose new `public` tables through the
   auto-generated REST API to the `anon` role. We revoke them on every migration and test that the revoke holds.
