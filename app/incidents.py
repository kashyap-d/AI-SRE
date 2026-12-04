"""Incident and approval persistence. SQL lives here so routes and runs stay readable."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg

from app.models import AMAlert, Approval, Incident, IncidentStatus

APPROVAL_TTL = timedelta(minutes=30)

_INCIDENT_COLS = (
    "id, fingerprint, service, severity, status, alert, root_cause, proposal, report, "
    "cost_usd::float8 AS cost_usd, created_at, updated_at"
)
_APPROVAL_COLS = "id, incident_id, tool, args, risk, status, decided_by, reason, expires_at"


def stable_hash(args: dict[str, Any]) -> str:
    """Hash of a tool call's arguments, independent of key order. The remediation server recomputes it."""
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def open_or_attach(pool: asyncpg.Pool, alert: AMAlert) -> tuple[UUID, bool]:
    """Create an incident for a firing alert, or return the open one for the same fingerprint.

    Returns (incident_id, created). Safe under concurrent webhooks: the partial unique index
    `one_open_incident_per_alert` decides the race, not application code.
    """
    new_id = uuid.uuid4()
    row = await pool.fetchrow(
        "INSERT INTO incidents (id, fingerprint, service, severity, status, alert) "
        "VALUES ($1, $2, $3, $4, 'investigating', $5) "
        "ON CONFLICT (fingerprint) WHERE status NOT IN ('resolved', 'escalated', 'closed') DO NOTHING "
        "RETURNING id",
        new_id,
        alert.fingerprint,
        alert.service,
        alert.severity,
        alert.model_dump(mode="json"),
    )
    if row is not None:
        return row["id"], True
    existing = await find_open(pool, alert.fingerprint)
    assert existing is not None, "conflict on an open incident that no longer exists"
    return existing, False


async def find_open(pool: asyncpg.Pool, fingerprint: str) -> UUID | None:
    found: UUID | None = await pool.fetchval(
        "SELECT id FROM incidents WHERE fingerprint = $1 AND status NOT IN ('resolved', 'escalated', 'closed')",
        fingerprint,
    )
    return found


async def get(pool: asyncpg.Pool, incident_id: UUID) -> Incident | None:
    row = await pool.fetchrow(f"SELECT {_INCIDENT_COLS} FROM incidents WHERE id = $1", incident_id)
    return Incident(**dict(row)) if row else None


async def list_recent(pool: asyncpg.Pool, limit: int = 50) -> list[Incident]:
    rows = await pool.fetch(f"SELECT {_INCIDENT_COLS} FROM incidents ORDER BY created_at DESC LIMIT $1", limit)
    return [Incident(**dict(r)) for r in rows]


async def update(pool: asyncpg.Pool, incident_id: UUID, *, status: IncidentStatus | None = None, **fields: Any) -> None:
    allowed = {"root_cause", "proposal", "report"}
    if unknown := set(fields) - allowed:
        raise ValueError(f"cannot update {unknown}")
    sets: list[str] = ["updated_at = now()"]
    args: list[Any] = [incident_id]
    if status is not None:
        args.append(status)
        sets.append(f"status = ${len(args)}")
    for col, value in fields.items():
        args.append(value)
        sets.append(f"{col} = ${len(args)}")
    await pool.execute(f"UPDATE incidents SET {', '.join(sets)} WHERE id = $1", *args)


async def ensure_pending_approval(
    pool: asyncpg.Pool, incident_id: UUID, tool: str, args: dict[str, Any], risk: str
) -> UUID:
    """Create the pending approval for this incident, or return the existing one.

    Idempotent on purpose: the agent's approval step re-runs from the top when it resumes.
    """
    existing = await pool.fetchval(
        "SELECT id FROM approvals WHERE incident_id = $1 AND status = 'pending'", incident_id
    )
    if existing is not None:
        return existing  # type: ignore[no-any-return]
    approval_id = await pool.fetchval(
        "INSERT INTO approvals (id, incident_id, tool, args, args_hash, risk, expires_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) "
        "ON CONFLICT (incident_id) WHERE status = 'pending' DO UPDATE SET incident_id = EXCLUDED.incident_id "
        "RETURNING id",
        uuid.uuid4(),
        incident_id,
        tool,
        args,
        stable_hash(args),
        risk,
        datetime.now(UTC) + APPROVAL_TTL,
    )
    return approval_id  # type: ignore[no-any-return]


async def ensure_approval(
    pool: asyncpg.Pool, approval_id: UUID, incident_id: UUID, tool: str, args: dict[str, Any], risk: str
) -> str:
    """Create the approval with a caller-chosen id if it doesn't exist yet; return its current status.

    The agent derives the id from the incident and the exact proposed call, so when its approval step re-runs
    after a resume it finds the same approval (now approved or rejected) instead of opening a new one.
    """
    await pool.execute(
        "INSERT INTO approvals (id, incident_id, tool, args, args_hash, risk, expires_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (id) DO NOTHING",
        approval_id,
        incident_id,
        tool,
        args,
        stable_hash(args),
        risk,
        datetime.now(UTC) + APPROVAL_TTL,
    )
    status: str = await pool.fetchval("SELECT status FROM approvals WHERE id = $1", approval_id)
    return status


async def decide(
    pool: asyncpg.Pool, incident_id: UUID, approval_id: UUID, approve: bool, decided_by: str, reason: str
) -> Approval | None:
    """Record a decision. Returns None if the approval isn't pending (already decided, expired or unknown).

    The `status = 'pending'` condition makes the first decision win when two people click at once.
    """
    row = await pool.fetchrow(
        f"UPDATE approvals SET status = $3, decided_by = $4, reason = $5, decided_at = now() "
        f"WHERE id = $1 AND incident_id = $2 AND status = 'pending' AND expires_at > now() "
        f"RETURNING {_APPROVAL_COLS}",
        approval_id,
        incident_id,
        "approved" if approve else "rejected",
        decided_by,
        reason,
    )
    return Approval(**dict(row)) if row else None


async def get_approval(pool: asyncpg.Pool, approval_id: UUID) -> Approval | None:
    row = await pool.fetchrow(f"SELECT {_APPROVAL_COLS} FROM approvals WHERE id = $1", approval_id)
    return Approval(**dict(row)) if row else None


async def expire_pending(pool: asyncpg.Pool, incident_id: UUID) -> int:
    result: str = await pool.execute(
        "UPDATE approvals SET status = 'expired', decided_at = now() WHERE incident_id = $1 AND status = 'pending'",
        incident_id,
    )
    return int(result.split()[-1])
