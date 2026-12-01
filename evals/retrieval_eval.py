"""Measure knowledge-base retrieval against the labelled set: recall@5 and MRR.

Run: `uv run python -m evals.retrieval_eval` (needs an ingested database; `make ingest`).
"""

import argparse
import asyncio
from pathlib import Path
from typing import Any

import asyncpg
import yaml

from app.db import create_pool
from rag.store import search

QUERIES = Path(__file__).parent / "retrieval" / "queries.yaml"


async def evaluate(pool: asyncpg.Pool, k: int = 5) -> dict[str, Any]:
    cases = yaml.safe_load(QUERIES.read_text())
    hits, rr, misses = 0, 0.0, []
    for case in cases:
        results = await search(pool, case["query"], case.get("service"), k=k)
        docs = list(dict.fromkeys(h.doc_id for h in results))
        rank = next((i + 1 for i, d in enumerate(docs) if d in case["expect"]), None)
        if rank:
            hits += 1
            rr += 1 / rank
        else:
            misses.append({"query": case["query"], "expected": case["expect"], "got": docs})
    n = len(cases)
    return {"cases": n, "recall_at_k": hits / n, "mrr": rr / n, "misses": misses}


async def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    args = parser.parse_args()
    pool = await create_pool(args.url)
    try:
        r = await evaluate(pool)
    finally:
        await pool.close()
    print(f"recall@5 {r['recall_at_k']:.2f}   MRR {r['mrr']:.2f}   ({r['cases']} queries)")
    for m in r["misses"]:
        print(f"  MISS {m['query']!r}\n       expected {m['expected']}\n       got      {m['got']}")


if __name__ == "__main__":
    asyncio.run(_main())
