"""What each agent step must return. Every model decision is one of these typed objects, never free text,
so routing, the approval card, the console and the evals all read the same fields."""

from typing import Literal

from pydantic import BaseModel, Field

from mcp_servers.common.core import KnownService

Category = Literal[
    "bad_change", "dependency_down", "resource_saturation", "memory_leak", "db_contention",
    "consumer_lag", "traffic_spike", "unknown",
]  # fmt: skip


class Triage(BaseModel):
    """First read of the alert (fast tier)."""

    service: KnownService = Field(description="the service the alert is about")
    symptom: str = Field(description="one short phrase, e.g. 'checkout error rate 27% (normally 0.2%)'")
    severity: Literal["sev1", "sev2", "sev3", "sev4"]
    is_noise: bool = Field(description="true only for known-harmless alerts (e.g. a flapping test alert)")


class RootCause(BaseModel):
    """The diagnosis (reasoning tier). Must cite evidence the agent actually collected."""

    category: Category
    service: KnownService = Field(description="the service where the cause is, not necessarily the alerting one")
    summary: str = Field(description="two or three sentences: what is wrong and how the evidence shows it")
    evidence_ids: list[str] = Field(min_length=1, description="ids like ev_3 from the investigation")
    ruled_out: list[str] = Field(default_factory=list, description="leads checked and rejected, e.g. a decoy deploy")
    confidence: float = Field(ge=0, le=1)


class RemediationProposal(BaseModel):
    """What to do next (reasoning tier). Only `action` proposals go to a person for approval."""

    kind: Literal["action", "escalate", "no_action"]
    tool: Literal["rollback_change", "restart_service"] | None = None
    args: dict[str, str] = Field(default_factory=dict, description="e.g. {'change_id': 'chg_0192'}")
    rationale: str
    expected_effect: str = Field(description="what verification should observe if this works")
    risk: Literal["low", "medium", "high"] = "low"


class ApprovalDecision(BaseModel):
    approval_id: str
    status: Literal["approved", "rejected", "expired"]
    decided_by: str | None = None
    reason: str | None = None


class IncidentReport(BaseModel):
    """Written at the end of every run (fast tier) and indexed into the knowledge base."""

    title: str
    summary: str
    cause: str
    evidence: list[str] = Field(description="the key findings, each with its evidence id")
    action: str = Field(description="what was done (or proposed and rejected, or escalated), and by whom")
    outcome: str
    follow_ups: list[str] = Field(default_factory=list)
