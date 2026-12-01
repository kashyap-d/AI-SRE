-- 003: store spend with 6 decimal places. Single model calls cost about $0.0001, so 4 places rounded each
-- charge (calls under $0.00005 vanished entirely). Found by the gateway's budget test.
ALTER TABLE incidents ALTER COLUMN cost_usd TYPE numeric(12, 6);
