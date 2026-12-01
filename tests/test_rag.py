"""Knowledge base: chunking, ingestion, hybrid search, and the retrieval eval as a regression gate."""

from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest

from app.db import create_pool
from evals.retrieval_eval import evaluate
from rag.chunking import chunk, load_dir, parse_markdown
from rag.store import KB_DIR, ingest_text, keyword_query, search, sync_dir

DOC = """---
service: payment
kind: runbook
---
# payment

Node.js service that charges cards.

## Symptoms and checks
- Error rate above 5% is user-facing.

## Actions
- Roll back a recent payment change.
"""


def test_markdown_is_split_into_titled_sections() -> None:
    doc = parse_markdown(DOC, "runbooks/payment", "kb/runbooks/payment.md")
    assert (doc.service, doc.kind, doc.title) == ("payment", "runbook", "payment")
    chunks = chunk(doc)
    assert [c.heading for c in chunks] == ["Overview", "Symptoms and checks", "Actions"]
    assert chunks[2].content.startswith("payment — Actions"), "each chunk carries its document title"
    assert chunks[1].source == "kb/runbooks/payment.md#symptoms-and-checks"


def test_long_sections_are_split_by_paragraph() -> None:
    long_body = "\n\n".join(f"Paragraph {i} " + "word " * 120 for i in range(4))
    chunks = chunk(parse_markdown(f"# big\n\n## Notes\n{long_body}\n", "runbooks/big", "kb/big.md"))
    assert len(chunks) >= 2 and all(len(c.content.split()) < 400 for c in chunks)


def test_kb_files_all_parse_with_metadata() -> None:
    docs = load_dir(KB_DIR)
    assert len(docs) >= 20
    assert {d.kind for d in docs} == {"runbook", "incident_report"}
    assert all(d.service and d.title and chunk(d) for d in docs)


def test_keyword_query_matches_any_word() -> None:
    assert keyword_query("checkout errors, checkout!") == "checkout or errors"
    assert keyword_query("!!!") == "nothing"


# ── needs the local embedding model and the test database ───────────────────
@pytest.fixture(scope="module")
async def kb(db_url: str) -> AsyncIterator[asyncpg.Pool]:
    try:
        from rag.models import embed_query

        embed_query("warm up")
    except Exception as exc:  # no network to download the model, for example
        pytest.skip(f"embedding model unavailable: {exc}")
    pool = await create_pool(db_url)
    await pool.execute("TRUNCATE kb_chunks")
    await sync_dir(pool)
    try:
        yield pool
    finally:
        await pool.close()


@pytest.mark.db
async def test_ingest_is_idempotent_and_removes_deleted_files(kb: asyncpg.Pool, tmp_path: Path) -> None:
    before = await kb.fetchval("SELECT count(*) FROM kb_chunks")
    await sync_dir(kb)
    assert await kb.fetchval("SELECT count(*) FROM kb_chunks") == before, "re-ingesting must not duplicate"
    # An agent-written report (not from kb/) survives a sync; a kb/ file that no longer exists does not.
    await ingest_text(kb, "incidents/agent-report-1", "# Agent report\n\n## Cause\nTest.", "incident:abc")
    await ingest_text(kb, "runbooks/deleted", "# Deleted\n\n## Notes\nGone.", "kb/runbooks/deleted.md")
    _, removed = await sync_dir(kb)
    assert removed >= 1
    docs = {r["doc_id"] for r in await kb.fetch("SELECT DISTINCT doc_id FROM kb_chunks")}
    assert "incidents/agent-report-1" in docs and "runbooks/deleted" not in docs
    await kb.execute("DELETE FROM kb_chunks WHERE doc_id = 'incidents/agent-report-1'")


@pytest.mark.db
async def test_search_finds_runbooks_by_identifier_and_meaning(kb: asyncpg.Pool) -> None:
    exact = await search(kb, "oteldemo.PaymentService/Charge STATUS_CODE_ERROR", "payment")
    assert exact[0].doc_id in {"runbooks/payment", "incidents/INC-2026-031"}
    meaning = await search(kb, "container memory keeps growing until it is killed")
    assert "runbooks/general-memory-leak" in {h.doc_id for h in meaning}
    assert all(not h.weak for h in exact[:2])


@pytest.mark.db
async def test_unrelated_queries_are_marked_weak_and_docs_are_capped(kb: asyncpg.Pool) -> None:
    hits = await search(kb, "how do I bake sourdough bread at home")
    assert hits and all(h.weak for h in hits), (
        "nothing in an SRE knowledge base should look like a good match"
    )
    many = await search(kb, "payment", k=10)
    per_doc = [h.doc_id for h in many]
    assert max(per_doc.count(d) for d in per_doc) <= 2


@pytest.mark.db
async def test_reranking_option_still_returns_results(kb: asyncpg.Pool) -> None:
    hits = await search(kb, "email memory leak after deploy", "email", rerank=True)
    assert hits and hits[0].doc_id in {
        "runbooks/email",
        "runbooks/general-memory-leak",
        "incidents/INC-2026-027",
    }


@pytest.mark.db
async def test_retrieval_quality_gate(kb: asyncpg.Pool) -> None:
    """Regression gate on evals/retrieval/queries.yaml. Baseline: recall@5 0.97, MRR 0.92."""
    result = await evaluate(kb)
    assert result["recall_at_k"] >= 0.90, result["misses"]
    assert result["mrr"] >= 0.85, result["misses"]
