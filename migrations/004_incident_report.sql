-- 004: the incident report the agent writes at the end of every run.
ALTER TABLE incidents ADD COLUMN report jsonb;
