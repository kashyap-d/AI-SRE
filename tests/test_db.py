"""The data layer: migrations, least-privilege roles, and the invariants the design relies on."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

from app.db import migrate, uses_transaction_pooler

pytestmark = pytest.mark.db


@asynccontextmanager
async def as_role(conn: asyncpg.Connection, role: str) -> AsyncIterator[None]:
    """Run statements as `role` inside a savepoint, so a permission error doesn't end the test transaction."""
    async with conn.transaction():
        await conn.execute(f"SET LOCAL ROLE {role}")
        yield


async def add_incident(
    conn: asyncpg.Connection, fingerprint: str = "fp-1", status: str = "investigating"
) -> uuid.UUID:
    iid = uuid.uuid4()
    await conn.execute(
        "INSERT INTO incidents (id, fingerprint, service, severity, status, alert) "
        "VALUES ($1, $2, 'checkout', 'sev2', $3, $4)",
        iid,
        fingerprint,
        status,
        json.dumps({"labels": {"alertname": "CheckoutErrorRateHigh"}}),
    )
    return iid


async def test_migrations_are_idempotent(db_url: str) -> None:
    assert await migrate(db_url) == []


async def test_api_role_cannot_read_lab_or_changes(conn: asyncpg.Connection) -> None:
    for table in ("lab.scenario_runs", "lab.change_reverts", "changes.change_log"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with as_role(conn, "copilot_api"):
                await conn.fetch(f"SELECT * FROM {table}")


async def test_api_role_appends_events_but_cannot_rewrite_them(conn: asyncpg.Connection) -> None:
    async with as_role(conn, "copilot_api"):
        iid = await add_incident(conn)
        await conn.execute(
            "INSERT INTO incident_events (incident_id, seq, type) VALUES ($1, 1, 'node_started')", iid
        )
    for stmt in ("UPDATE incident_events SET type = 'x'", "DELETE FROM incident_events"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with as_role(conn, "copilot_api"):
                await conn.execute(stmt)


async def test_changes_role_reads_only_the_change_log(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "INSERT INTO changes.change_log (id, service, kind, version, summary, actor, at) "
        "VALUES ('chg_1','payment','deploy','2.4.1','Switch SDK','ci-bot', now())"
    )
    async with as_role(conn, "mcp_changes"):
        rows = await conn.fetch("SELECT id FROM changes.change_log")
    assert [r["id"] for r in rows] == ["chg_1"]
    for table in ("incidents", "lab.change_reverts"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with as_role(conn, "mcp_changes"):
                await conn.fetch(f"SELECT * FROM {table}")


async def test_remediation_role_can_only_mark_approvals_used(conn: asyncpg.Connection) -> None:
    iid = await add_incident(conn)
    aid = uuid.uuid4()
    await conn.execute(
        "INSERT INTO approvals (id, incident_id, tool, args, args_hash, risk, status, expires_at) "
        "VALUES ($1,$2,'rollback_change','{}','h','low','approved',$3)",
        aid,
        iid,
        datetime.now(UTC) + timedelta(minutes=30),
    )
    async with as_role(conn, "mcp_remediation"):
        await conn.execute("UPDATE approvals SET used_at = now() WHERE id = $1", aid)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with as_role(conn, "mcp_remediation"):
            await conn.execute("UPDATE approvals SET status = 'approved' WHERE id = $1", aid)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with as_role(conn, "mcp_remediation"):
            await conn.execute(
                "INSERT INTO approvals (id, incident_id, tool, args, args_hash, risk, expires_at) "
                "VALUES ($1,$2,'restart_service','{}','h','low', now())",
                uuid.uuid4(),
                iid,
            )


async def test_eval_harness_reads_answer_keys(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "INSERT INTO lab.scenario_runs (id, scenario, flags, expected) "
        "VALUES ($1, 'payment-bad-deploy', '{}', '{}')",
        uuid.uuid4(),
    )
    async with as_role(conn, "eval_harness"):
        assert len(await conn.fetch("SELECT * FROM lab.scenario_runs")) == 1


async def test_one_open_incident_per_alert(conn: asyncpg.Connection) -> None:
    first = await add_incident(conn, "fp-dup")
    with pytest.raises(asyncpg.UniqueViolationError):
        async with conn.transaction():
            await add_incident(conn, "fp-dup")
    await conn.execute("UPDATE incidents SET status = 'resolved' WHERE id = $1", first)
    await add_incident(conn, "fp-dup")  # the same alert firing again later is a new incident


async def test_one_pending_approval_per_incident(conn: asyncpg.Connection) -> None:
    iid = await add_incident(conn)
    insert = (
        "INSERT INTO approvals (id, incident_id, tool, args, args_hash, risk, expires_at) "
        "VALUES ($1,$2,'rollback_change','{}','h','low', now())"
    )
    await conn.execute(insert, uuid.uuid4(), iid)
    with pytest.raises(asyncpg.UniqueViolationError):
        async with conn.transaction():
            await conn.execute(insert, uuid.uuid4(), iid)


async def test_lockdown_revokes_supabase_api_roles(db_url: str) -> None:
    c = await asyncpg.connect(db_url)
    try:
        await c.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='anon') "
            "THEN CREATE ROLE anon NOLOGIN; END IF; END $$;"
        )
        await c.execute("GRANT SELECT ON incidents TO anon")
        assert await c.fetchval("SELECT has_table_privilege('anon', 'incidents', 'SELECT')")
        await migrate(db_url)  # the lockdown step runs on every migrate
        assert not await c.fetchval("SELECT has_table_privilege('anon', 'incidents', 'SELECT')")
    finally:
        await c.close()


def test_transaction_pooler_detection() -> None:
    assert uses_transaction_pooler("postgresql://u:p@aws-0-eu.pooler.supabase.com:6543/postgres")
    assert not uses_transaction_pooler("postgresql://u:p@aws-0-eu.pooler.supabase.com:5432/postgres")
    assert not uses_transaction_pooler("postgresql://oncall:oncall@localhost:5432/oncall")
