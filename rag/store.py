"""Ingest documents into `kb_chunks` and search them.

Search pipeline: query → vector top 20 + keyword top 20 → weighted RRF fusion (SQL) → at most 2 chunks
per document → top k. An optional cross-encoder rerank step exists but is off by default.

Measured on evals/retrieval (30 labelled queries, 8 deliberately hard):
- vector only: recall@5 0.97, MRR 0.92 (hard: 0.88 / 0.88)
- keyword only: 0.90 / 0.78 (hard: 0.62 / 0.54)
- hybrid, keyword weight 1.0: 0.97 / 0.89 (hard: 0.88 / 0.79)
- hybrid, keyword weight 0.5: 0.97 / 0.92 (hard: 0.88 / 0.88)  ← default
- reranking on top: no gain here, about 1 s of CPU per search, and on loose paraphrases the reranker (trained
  on web search) scores every passage near -11, so letting it overrule the first stage cut hard
  recall to 0.62.
"""

import argparse
import asyncio
import re
from collections import Counter
from pathlib import Path

import asyncpg
from pydantic import BaseModel

from app.db import create_pool
from rag import models
from rag.chunking import Chunk, Doc, chunk, load_dir, parse_markdown

HYBRID_SQL = (Path(__file__).parent / "hybrid.sql").read_text()
KB_DIR = Path(__file__).resolve().parent.parent / "kb"

CANDIDATES = 20
RRF_K = 60
KEYWORD_WEIGHT = 0.5
WEAK_SIMILARITY = 0.60  # cosine similarity below this: shown to the model labelled as a weak match
PER_DOC = 2
# No boost for the alert's own service: measured, it lowered MRR, because the cause of an alert is often
# in another service (a checkout alert caused by payment), and boosting checkout pushed the answer down.


class KBHit(BaseModel):
    doc_id: str
    kind: str
    service: str
    heading: str
    content: str
    source: str
    score: float  # fused ranking score
    similarity: float  # cosine similarity between query and chunk embeddings
    weak: bool  # true when the match is poor; the agent is told not to lean on it


async def ingest_docs(pool: asyncpg.Pool, docs: list[Doc]) -> int:
    """Replace each document's chunks (idempotent: re-ingesting a file never duplicates it)."""
    total = 0
    for doc in docs:
        chunks = chunk(doc)
        vectors = models.embed_passages([c.content for c in chunks])
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM kb_chunks WHERE doc_id = $1", doc.doc_id)
            await conn.executemany(
                "INSERT INTO kb_chunks (doc_id, kind, service, heading, content, source, embedding) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7::vector)",
                [_row(c, v) for c, v in zip(chunks, vectors, strict=True)],
            )
        total += len(chunks)
    return total


def _row(c: Chunk, v: list[float]) -> tuple[str, str, str, str, str, str, str]:
    return (c.doc_id, c.kind, c.service, c.heading, c.content, c.source, models.to_pgvector(v))


async def sync_dir(pool: asyncpg.Pool, kb_dir: Path = KB_DIR) -> tuple[int, int]:
    """Ingest every Markdown file under kb/ and remove chunks of files that were deleted.

    Returns (chunks written, documents removed). Agent-written incident reports (not from kb/) are untouched.
    """
    docs = load_dir(kb_dir)
    written = await ingest_docs(pool, docs)
    removed = await pool.execute(
        "DELETE FROM kb_chunks WHERE source LIKE 'kb/%' AND NOT (doc_id = ANY($1::text[]))",
        [d.doc_id for d in docs],
    )
    return written, int(removed.split()[-1])


async def ingest_text(pool: asyncpg.Pool, doc_id: str, markdown: str, source: str) -> int:
    """Index one Markdown document from elsewhere, e.g. an incident report the agent wrote."""
    return await ingest_docs(pool, [parse_markdown(markdown, doc_id, source)])


_WORD = re.compile(r"[A-Za-z0-9_]{2,}")


def keyword_query(text: str) -> str:
    """Any-word match for Postgres full-text search: 'checkout errors high' → 'checkout or errors or high'."""
    return " or ".join(dict.fromkeys(_WORD.findall(text))) or "nothing"


async def search(
    pool: asyncpg.Pool, query: str, service: str | None = None, k: int = 5, *, rerank: bool = False
) -> list[KBHit]:
    """Top-k knowledge-base chunks for `query`.

    `service` is accepted for logging; it does not boost results. Measured, boosting the alert's own service
    lowered MRR, because an alert's cause is often in another service (a checkout alert caused by payment).
    """
    rows = await pool.fetch(
        HYBRID_SQL,
        models.to_pgvector(models.embed_query(query)),
        keyword_query(query),
        CANDIDATES,
        KEYWORD_WEIGHT,
    )
    if not rows:
        return []
    order = list(range(len(rows)))
    if rerank:  # fuse first-stage and reranker ranks; never let the reranker overrule the first stage alone
        logits = models.rerank(query, [r["content"] for r in rows])
        by_logit = {i: pos + 1 for pos, i in enumerate(sorted(order, key=lambda i: -logits[i]))}
        order.sort(key=lambda i: -(1 / (RRF_K + i + 1) + 1 / (RRF_K + by_logit[i])))
    per_doc: Counter[str] = Counter()
    out = []
    for i in order:
        row = rows[i]
        if per_doc[row["doc_id"]] >= PER_DOC:
            continue
        per_doc[row["doc_id"]] += 1
        out.append(
            KBHit(
                **{f: row[f] for f in ("doc_id", "kind", "service", "heading", "content", "source")},
                score=row["rrf"],
                similarity=row["similarity"],
                weak=row["similarity"] < WEAK_SIMILARITY,
            )
        )
        if len(out) == k:
            break
    return out


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Ingest kb/ into the knowledge base, or search it.")
    parser.add_argument("--url", help="database URL (defaults to DATABASE_URL)")
    parser.add_argument("--search", help="run a search instead of ingesting")
    parser.add_argument("--service", help="the alert's service, for the search boost")
    args = parser.parse_args()
    pool = await create_pool(args.url)
    try:
        if args.search:
            for h in await search(pool, args.search, args.service):
                print(f"{h.similarity:.2f}{'  weak' if h.weak else '      '}  {h.source}")
        else:
            written, removed = await sync_dir(pool)
            print(f"indexed {written} chunks; removed {removed} stale")
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(_main())
