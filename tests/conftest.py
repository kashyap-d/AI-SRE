import os
from collections.abc import AsyncIterator

import asyncpg
import pytest

from app.db import migrate

TEST_DB_URL = os.environ.get("DATABASE_URL_TEST", "postgresql://oncall:oncall@localhost:5432/oncall_test")


async def _reset(url: str) -> None:
    conn = await asyncpg.connect(url)
    try:
        await conn.execute(
            "DROP SCHEMA IF EXISTS changes CASCADE; DROP SCHEMA IF EXISTS lab CASCADE;"
            "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;"
            # Real Postgres and Supabase grant this by default; a recreated schema doesn't.
            "GRANT USAGE ON SCHEMA public TO PUBLIC;"
        )
    finally:
        await conn.close()


@pytest.fixture(scope="session")
async def db_url() -> AsyncIterator[str]:
    """A freshly migrated test database. Skips DB tests when none is reachable."""
    try:
        await _reset(TEST_DB_URL)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"test database not reachable ({exc}); set DATABASE_URL_TEST or run `make db-up`")
    await migrate(TEST_DB_URL)
    yield TEST_DB_URL


@pytest.fixture
async def conn(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection whose work is rolled back after each test."""
    c = await asyncpg.connect(db_url)
    tx = c.transaction()
    await tx.start()
    try:
        yield c
    finally:
        await tx.rollback()
        await c.close()
