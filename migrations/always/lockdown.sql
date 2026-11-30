-- Runs after every migrate, so new tables are covered too.
-- Supabase grants its REST API roles (anon, authenticated) access to tables in `public` by
-- default. This app never uses the Supabase client API, so those roles get nothing.
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public, changes, lab FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public, changes, lab FROM %I', r);
      EXECUTE format('REVOKE ALL ON SCHEMA changes, lab FROM %I', r);
      EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', r);
    END IF;
  END LOOP;
END $$;
