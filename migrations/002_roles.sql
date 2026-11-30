-- 002_roles: one role per component, least privilege.
-- Roles are NOLOGIN groups. Each deployment creates its own login users with passwords
-- and grants them one of these roles (see docs/learn/02-data-layer.md), so no password
-- ever lives in a migration.

DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['copilot_api', 'mcp_changes', 'mcp_remediation', 'lab_controller', 'eval_harness'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN', r);
    END IF;
    EXECUTE format('ALTER ROLE %I SET search_path = public, extensions', r);
  END LOOP;
END $$;

-- Nobody gets anything by default on our schemas.
REVOKE ALL ON SCHEMA changes, lab FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;

-- ── copilot_api: the API and the agent (same process) ────────────────────────
GRANT USAGE ON SCHEMA public TO copilot_api;
GRANT SELECT, INSERT, UPDATE ON incidents TO copilot_api;
GRANT SELECT, INSERT ON incident_events TO copilot_api;           -- append-only: no UPDATE or DELETE
GRANT SELECT, INSERT, UPDATE ON approvals TO copilot_api;
GRANT SELECT, INSERT, DELETE ON kb_chunks TO copilot_api;
-- No access to schemas `changes` or `lab`, and none to remediation_audit.

-- ── mcp_changes: reads the change log, nothing else ──────────────────────────
GRANT USAGE ON SCHEMA changes TO mcp_changes;
GRANT SELECT ON changes.change_log TO mcp_changes;

-- ── mcp_remediation: verifies approvals, finds the flag to revert, audits ────
GRANT USAGE ON SCHEMA public, lab TO mcp_remediation;
GRANT SELECT ON approvals TO mcp_remediation;
GRANT UPDATE (used_at) ON approvals TO mcp_remediation;          -- can only mark an approval used
GRANT SELECT ON lab.change_reverts TO mcp_remediation;
GRANT INSERT ON remediation_audit TO mcp_remediation;

-- ── lab_controller: sets up scenarios ────────────────────────────────────────
GRANT USAGE ON SCHEMA changes, lab TO lab_controller;
GRANT SELECT, INSERT, UPDATE, DELETE ON changes.change_log TO lab_controller;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA lab TO lab_controller;

-- ── eval_harness: reads outcomes and answer keys to score runs ───────────────
GRANT USAGE ON SCHEMA public, lab TO eval_harness;
GRANT SELECT ON incidents, incident_events, approvals, remediation_audit TO eval_harness;
GRANT SELECT ON lab.scenario_runs TO eval_harness;
