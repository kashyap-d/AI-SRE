"""Local embedding and reranking models (no API calls, works offline once downloaded).

- Embeddings: BAAI/bge-small-en-v1.5, 384 dimensions, via fastembed (ONNX, CPU).
- Reranker: a small cross-encoder that scores (query, passage) pairs directly; slower than embeddings,
  so it only re-scores the top candidates.
"""

import os
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

# Plain HTTPS downloads from Hugging Face work through strict proxies; the Xet protocol needs more hosts.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
DIMENSIONS = 384
CACHE_DIR = Path(os.environ.get("MODELS_CACHE_DIR", Path.home() / ".cache" / "fastembed"))


@lru_cache
def embedder() -> TextEmbedding:
    return TextEmbedding(EMBED_MODEL, cache_dir=str(CACHE_DIR))


@lru_cache
def reranker() -> TextCrossEncoder:
    return TextCrossEncoder(RERANK_MODEL, cache_dir=str(CACHE_DIR))


def embed_passages(texts: Sequence[str]) -> list[list[float]]:
    return [v.tolist() for v in embedder().passage_embed(list(texts))]


def embed_query(text: str) -> list[float]:
    """bge models expect a short instruction prefix on queries; fastembed's query_embed adds it."""
    return next(iter(embedder().query_embed(text))).tolist()  # type: ignore[no-any-return]


def rerank(query: str, passages: Sequence[str]) -> list[float]:
    return [float(s) for s in reranker().rerank(query, list(passages))]


def to_pgvector(vec: Sequence[float]) -> str:
    """pgvector's text format; the SQL casts it with ::vector."""
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
