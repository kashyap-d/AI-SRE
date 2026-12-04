"""Request and response shapes for the HTTP API."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

IncidentStatus = Literal["investigating", "awaiting_approval", "remediating", "resolved", "escalated", "closed"]
OPEN_STATUSES: tuple[IncidentStatus, ...] = ("investigating", "awaiting_approval", "remediating")


class AMAlert(BaseModel):
    """One alert inside an Alertmanager webhook (trimmed to the fields we use)."""

    status: Literal["firing", "resolved"]
    labels: dict[str, str]
    annotations: dict[str, str] = {}
    startsAt: datetime
    endsAt: datetime | None = None
    fingerprint: str = Field(min_length=1)

    @property
    def name(self) -> str:
        return self.labels.get("alertname", "unknown")

    @property
    def service(self) -> str:
        return self.labels.get("service") or self.labels.get("service_name") or "unknown"

    @property
    def severity(self) -> str:
        return self.labels.get("severity", "sev3")


class AMWebhook(BaseModel):
    """Alertmanager's webhook payload, version 4."""

    version: str = "4"
    status: Literal["firing", "resolved"]
    groupKey: str = ""
    receiver: str = ""
    alerts: list[AMAlert] = Field(min_length=1)


class WebhookResult(BaseModel):
    incident_id: UUID
    fingerprint: str
    outcome: Literal["created", "repeated", "resolved", "ignored"]


class Incident(BaseModel):
    id: UUID
    fingerprint: str
    service: str
    severity: str
    status: IncidentStatus
    alert: dict[str, Any]
    root_cause: dict[str, Any] | None = None
    proposal: dict[str, Any] | None = None
    report: dict[str, Any] | None = None
    cost_usd: float
    created_at: datetime
    updated_at: datetime


class Event(BaseModel):
    incident_id: UUID
    seq: int
    type: str
    node: str | None = None
    payload: dict[str, Any] = {}
    created_at: datetime


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=2000)
    decided_by: str = Field(default="engineer", min_length=1, max_length=100)


class Approval(BaseModel):
    id: UUID
    incident_id: UUID
    tool: str
    args: dict[str, Any]
    risk: str
    status: Literal["pending", "approved", "rejected", "expired"]
    decided_by: str | None = None
    reason: str | None = None
    expires_at: datetime
