"""Database access: connection pool and the migration runner.

Supabase's pooler in transaction mode (port 6543) hands each transaction to any backend
connection, so server-side prepared statements can't be reused. asyncpg caches them by
default; we turn the cache off for pooled URLs.
"""

import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlparse

import asyncpg

from app.settings import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def uses_transaction_pooler(url: str) -> bool:
    """Supabase serves transaction-mode pooling on port 6543 (session mode is 5432)."""
    return urlparse(url).port == 6543


async def create_pool(url: str | None = None, *, min_size: int = 1, max_size: int = 10) -> asyncpg.Pool:
    dsn = url or get_settings().database_url.get_secret_value()
    cache = 0 if uses_transaction_pooler(dsn) else 100
    pool = await asyncpg.create_pool(
        dsn, min_size=min_size, max_size=max_size, statement_cache_size=cache, init=_init_connection
    )
    assert pool is not None
    return pool


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Let the app pass and receive dicts for json/jsonb columns."""
    for typ in ("json", "jsonb"):
        await conn.set_type_codec(typ, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


def migration_files() -> list[Path]:
    return sorted(p for p in MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))


async def migrate(url: str | None = None) -> list[str]:
    """Apply pending migrations in order, each in its own transaction, then the lockdown step.

    Returns the versions applied in this run.
    """
    dsn = url or get_settings().migrations_url
    conn = await asyncpg.connect(dsn, statement_cache_size=0)
    applied: list[str] = []
    try:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS public.schema_migrations "
            "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r["version"] for r in await conn.fetch("SELECT version FROM public.schema_migrations")}
        for path in migration_files():
            version = path.stem
            if version in done:
                continue
            async with conn.transaction():
                await conn.execute(path.read_text())
                await conn.execute("INSERT INTO public.schema_migrations (version) VALUES ($1)", version)
            applied.append(version)
        for path in sorted((MIGRATIONS_DIR / "always").glob("*.sql")):
            await conn.execute(path.read_text())
    finally:
        await conn.close()
    return applied


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply database migrations.")
    parser.add_argument("--url", help="database URL (defaults to DATABASE_SESSION_URL or DATABASE_URL)")
    args = parser.parse_args()
    applied = asyncio.run(migrate(args.url))
    print("applied:", ", ".join(applied) if applied else "nothing (up to date)")


if __name__ == "__main__":
    main()
