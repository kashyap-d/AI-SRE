-- Hybrid search: a vector ranking and a keyword ranking, fused with weighted reciprocal rank fusion (RRF).
-- $1 query embedding (text, cast to vector) · $2 keyword query (websearch syntax)
-- $3 candidates per list · $4 keyword weight (vector weight is 1)
-- score = 1/(60 + vector rank) + $4/(60 + keyword rank). Measured on evals/retrieval: a keyword weight of
-- 0.5 ties pure vector search on this corpus and keeps exact identifiers (error strings, span names) findable.
WITH v AS (
  SELECT id, row_number() OVER (ORDER BY embedding <=> $1::vector) AS r
  FROM kb_chunks
  ORDER BY embedding <=> $1::vector
  LIMIT $3
), k AS (
  SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS r
  FROM kb_chunks, websearch_to_tsquery('english', $2) AS q
  WHERE tsv @@ q
  ORDER BY ts_rank_cd(tsv, q) DESC
  LIMIT $3
), fused AS (
  SELECT id, SUM(w / (60 + r)) AS rrf
  FROM (SELECT id, r, 1.0 AS w FROM v UNION ALL SELECT id, r, $4::float8 AS w FROM k) AS both_lists
  GROUP BY id
)
SELECT c.id, c.doc_id, c.kind, c.service, c.heading, c.content, c.source, f.rrf::float8 AS rrf,
       (1 - (c.embedding <=> $1::vector))::float8 AS similarity
FROM fused AS f
JOIN kb_chunks AS c USING (id)
ORDER BY f.rrf DESC
LIMIT $3;
