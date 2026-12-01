# 05 · Knowledge base and search

**What was built:** the agent's memory of how this system works. 20 runbooks (one per demo service plus general ones
for errors, latency, memory, consumer lag, traffic, rollback policy and escalation) and 3 past incident reports are split
into sections, embedded with a local model, stored in Postgres with pgvector, and searched with hybrid search. A labelled
query set measures search quality and gates CI.

The most important lesson is in concept 5: **the textbook pipeline was measured, and part of it was removed.**

## Files to read (in this order)
| File | What it does |
|---|---|
| `kb/runbooks/*.md`, `kb/incidents/*.md` | The content, with `service` and `kind` in front matter |
| `rag/chunking.py` | Splits Markdown into titled sections |
| `rag/models.py` | Local embedding model (and the optional reranker) |
| `rag/hybrid.sql` | Vector + keyword search fused in one SQL query |
| `rag/store.py` | Ingest, sync, search; the measured results are in its docstring |
| `evals/retrieval/queries.yaml`, `evals/retrieval_eval.py` | 30 labelled queries; recall@5 and MRR |
| `tests/test_rag.py` | Chunking, ingestion, search behaviour, and the quality gate |

## Concepts

**1. Chunking.** Search returns pieces, not whole files. Each `##` section becomes one chunk, prefixed with its document
title ("payment — Actions"), so a chunk still makes sense alone. Long sections are split by paragraph at about 300 words.
Every chunk keeps a `source` like `kb/runbooks/payment.md#actions`, so the agent can cite where advice came from.

**2. Embeddings.** An embedding model turns text into a list of 384 numbers such that texts with similar meaning land
close together. `bge-small-en-v1.5` runs locally on CPU: no API cost, no data leaving the machine, works in CI. Queries get a
short instruction prefix (bge models are trained that way); passages don't.

**3. Two kinds of search, fused.**
- *Vector search* (pgvector, cosine distance, HNSW index) finds meaning: "container keeps eating memory" matches the
  memory-leak runbook with no words in common.
- *Keyword search* (Postgres full-text, GIN index) finds exact strings: `oteldemo.PaymentService/Charge`, error codes.
- *Reciprocal rank fusion* combines the two rankings without comparing their incompatible scores: each list contributes
  `weight / (60 + rank)`. Keyword results get weight 0.5.

**4. Measuring retrieval.** `recall@5`: for what share of queries is a correct document in the top 5? `MRR` (mean
reciprocal rank): how high is the first correct one? (1.0 = always first; 0.5 = usually second.) The labelled set has 22
straightforward queries and 8 deliberately hard ones: exact identifiers and paraphrases with little word overlap.

**5. What the measurements changed.**
| Pipeline | recall@5 | MRR | hard recall@5 | hard MRR |
|---|---|---|---|---|
| keyword only | 0.90 | 0.78 | 0.62 | 0.54 |
| vector only | 0.97 | 0.92 | 0.88 | 0.88 |
| hybrid, keyword weight 1.0 | 0.97 | 0.89 | 0.88 | 0.79 |
| **hybrid, keyword weight 0.5 (chosen)** | **0.97** | **0.92** | **0.88** | **0.88** |
| + cross-encoder rerank overruling the first stage | 0.90 | 0.86 | 0.62 | 0.62 |

- The reranker, the step every RAG tutorial adds, made things worse here. It was trained on web search, and for jargon or
  paraphrases it scores every passage about the same, so its order is noise. It's kept behind `rerank=True` (fused with
  the first-stage ranking, never overruling it) for re-testing as the corpus grows.
- Boosting the alert's own service hurt too: a checkout alert is often *caused* by payment, so favouring checkout pushed
  the real answer down.
- Weighted hybrid ties vector-only today. We keep it because the corpus will grow with agent-written incident reports
  full of exact error strings, which keyword search handles best; the eval will tell us if that bet is wrong.

**6. Knowing when nothing matches.** Hits below 0.60 cosine similarity are marked `weak`. "How do I bake sourdough bread"
returns only weak hits, and the agent will be told not to lean on them. Better an honest "no runbook" than noise.

**7. Keeping it in sync.** `make ingest` replaces each file's chunks (re-running never duplicates) and removes chunks of
deleted files. Incident reports the agent writes later come from elsewhere and are never removed by a sync.

## Try it
```bash
make ingest
```
```bash
make eval-retrieval
```
```bash
uv run python -m rag.store --search "payment Charge errors invalid token after deploy"
```

**Predict, then change:** in `rag/store.py`, set `KEYWORD_WEIGHT = 1.0`. Predict what happens to MRR and why, then run
`make eval-retrieval`. (Answer: MRR drops from 0.92 to about 0.89. Equal weighting lets keyword matches on common words
like "errors" or "deploy" outrank better semantic matches.) Revert afterwards.

**Known gap:** "messages piling up and not being processed" misses the consumer-lag runbook. The honest fix is writing
runbooks in the words people use ("backlog", "piling up"), not tuning the search to the test set.

## Interview questions you should be able to answer
1. **Why hybrid search instead of only vector search?** Vectors find meaning, keywords find exact identifiers like span
   names and error codes; incidents need both. Measured here, weighted hybrid ties vector-only today and protects the
   identifier case as the corpus grows.
2. **Did you use a reranker? Why not?** We built one and measured it. On this corpus it added about a second per query
   and hurt results on paraphrases, because a web-trained cross-encoder can't separate SRE jargon. It's behind a flag,
   fused rather than overruling, and re-tested by the eval.
3. **How do you evaluate retrieval?** A labelled set of alert-style queries with acceptable documents, including
   deliberately hard ones; recall@5 and MRR; the eval runs in CI with thresholds.
4. **How do you handle queries with no good answer?** A similarity threshold marks weak hits; the agent is told not to
   rely on them, rather than being fed irrelevant context.
5. **Why pgvector rather than a dedicated vector database?** A few hundred chunks, one database for everything, hybrid
   search in a single SQL query, and least-privilege roles already in place. We'd revisit at millions of chunks.
