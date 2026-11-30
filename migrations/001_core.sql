-- 001_core: schemas, extension and tables.
-- Runs on Supabase and on plain Postgres. Supabase may already have `vector` in the
-- `extensions` schema, so `extensions` is on the search path for type resolution.

SET search_path = public, extensions;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS changes;   -- planted deploys and config changes (agent can read via MCP)
CREATE SCHEMA IF NOT EXISTS lab;       -- answer keys and change->flag mapping (agent must never read)

-- ── incidents: one row per alert ─────────────────────────────────────────────
CREATE TABLE incidents (
  id          uuid PRIMARY KEY,
  fingerprint text NOT NULL,                       -- Alertmanager fingerprint, the dedupe key
  service     text NOT NULL,
  severity    text NOT NULL,
  status      text NOT NULL CHECK (status IN
                ('investigating', 'awaiting_approval', 'remediating', 'resolved', 'escalated', 'closed')),
  alert       jsonb NOT NULL,
  root_cause  jsonb,
  proposal    jsonb,
  cost_usd    numeric(10, 4) NOT NULL DEFAULT 0,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
-- At most one open incident per alert: repeats of a firing alert attach to it instead.
CREATE UNIQUE INDEX one_open_incident_per_alert ON incidents (fingerprint)
  WHERE status NOT IN ('resolved', 'escalated', 'closed');
CREATE INDEX incidents_created_at ON incidents (created_at DESC);

-- ── incident_events: append-only log that feeds SSE, audit and evals ─────────
CREATE TABLE incident_events (
  incident_id uuid NOT NULL REFERENCES incidents (id) ON DELETE CASCADE,
  seq         bigint NOT NULL,
  type        text NOT NULL,                       -- node_started, tool_call, tool_result, llm_call, ...
  node        text,
  payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (incident_id, seq)
);

-- ── approvals: what a person decided, exactly as it will be executed ─────────
CREATE TABLE approvals (
  id          uuid PRIMARY KEY,
  incident_id uuid NOT NULL REFERENCES incidents (id) ON DELETE CASCADE,
  tool        text NOT NULL,
  args        jsonb NOT NULL,
  args_hash   text NOT NULL,                       -- stable hash of args; the remediation server checks it
  risk        text NOT NULL CHECK (risk IN ('low', 'medium', 'high')),
  status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
  decided_by  text,
  reason      text,
  requested_at timestamptz NOT NULL DEFAULT now(),
  decided_at  timestamptz,
  expires_at  timestamptz NOT NULL,
  used_at     timestamptz                          -- set once by the remediation server: single use
);
-- One pending approval per incident; `ensure_pending` upserts against this.
CREATE UNIQUE INDEX one_pending_approval_per_incident ON approvals (incident_id) WHERE status = 'pending';

-- ── remediation_audit: every action the remediation server attempted ─────────
CREATE TABLE remediation_audit (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  approval_id uuid REFERENCES approvals (id),
  tool        text NOT NULL,
  args        jsonb NOT NULL,
  outcome     text NOT NULL CHECK (outcome IN ('applied', 'refused', 'failed')),
  detail      text,
  at          timestamptz NOT NULL DEFAULT now()
);

-- ── kb_chunks: runbooks and incident reports for hybrid search ───────────────
CREATE TABLE kb_chunks (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  doc_id     text NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('runbook', 'incident_report')),
  service    text NOT NULL,                        -- a demo service name, or 'general'
  heading    text,
  content    text NOT NULL,
  source     text NOT NULL,                        -- file path or incident id
  embedding  vector(384) NOT NULL,
  tsv        tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(heading, '') || ' ' || content)) STORED,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX kb_chunks_embedding ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX kb_chunks_tsv ON kb_chunks USING gin (tsv);
CREATE INDEX kb_chunks_service ON kb_chunks (service);

-- ── changes.change_log: what the agent sees as "recent changes" ──────────────
CREATE TABLE changes.change_log (
  id       text PRIMARY KEY,                       -- e.g. chg_0192
  service  text NOT NULL,
  kind     text NOT NULL CHECK (kind IN ('deploy', 'config')),
  version  text,
  summary  text NOT NULL,
  actor    text NOT NULL,
  at       timestamptz NOT NULL
);
CREATE INDEX change_log_service_at ON changes.change_log (service, at DESC);

-- ── lab: hidden from the agent ───────────────────────────────────────────────
CREATE TABLE lab.change_reverts (
  change_id   text PRIMARY KEY REFERENCES changes.change_log (id) ON DELETE CASCADE,
  flag        text NOT NULL,                       -- flagd flag the change "turned on"
  off_variant text NOT NULL DEFAULT 'off'
);

CREATE TABLE lab.scenario_runs (
  id          uuid PRIMARY KEY,
  scenario    text NOT NULL,
  flags       jsonb NOT NULL,
  expected    jsonb NOT NULL,                      -- answer key: cause, action, forbidden actions
  started_at  timestamptz NOT NULL DEFAULT now(),
  alert_expected_by timestamptz,
  incident_id uuid,
  ended_at    timestamptz
);
