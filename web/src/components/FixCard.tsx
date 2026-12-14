import { useState } from "react";
import { api, ApiError, type Incident, type IncidentEvent } from "../api";
import { args, isOpen } from "../format";

const NAME_KEY = "oncall-decided-by";

interface Props {
  incident: Incident;
  events: IncidentEvent[];
  onDecided: () => void;
}

// The proposed fix, and while it waits, the approve/reject controls. This is the only place in the
// product that can make the agent change anything.
export function FixCard({ incident, events, onDecided }: Props) {
  const request = [...events].reverse().find((e) => e.type === "approval_request");
  const decision = request
    ? events.find((e) => e.type === "decision" && e.payload.approval_id === request.payload.approval_id)
    : undefined;
  const proposal = incident.proposal;
  if (!request && !proposal) return null;

  const p = request?.payload ?? proposal!;
  // Pending is read from the event log, not the status: the agent writes the request event *before* it sets
  // `awaiting_approval`, so a refetch triggered by that event can still see the old status.
  const pending = Boolean(request) && !decision && isOpen(incident.status);
  const warnings: string[] = (request?.payload.warnings as string[] | undefined) ?? [];

  if (!request && proposal && proposal.kind !== "action") {
    return (
      <section className="card fix">
        <h2 className="card-title">Proposed next step</h2>
        <p>
          <strong>{proposal.kind === "escalate" ? "Escalate to a human" : "No action needed"}</strong>
        </p>
        <p className="muted">{proposal.rationale}</p>
      </section>
    );
  }

  return (
    <section className={`card fix ${pending ? "pending" : ""}`} aria-live="polite">
      <div className="card-title-row">
        <h2 className="card-title">{pending ? "Approval needed" : "Proposed fix"}</h2>
        <span className={`risk risk-${p.risk}`}>{p.risk} risk</span>
      </div>
      <code className="call">
        {p.tool}({args((p.args ?? {}) as Record<string, unknown>)})
      </code>
      {p.rationale && <p>{p.rationale}</p>}
      {p.expected_effect && (
        <p className="muted small">
          <strong>Expected effect:</strong> {p.expected_effect}
        </p>
      )}
      {warnings.map((w) => (
        <div key={w} className="callout warn small">
          {w}
        </div>
      ))}
      {pending && request && (
        <DecisionForm incidentId={incident.id} approvalId={String(request.payload.approval_id)} onDecided={onDecided} />
      )}
      {decision && <DecisionResult payload={decision.payload} />}
    </section>
  );
}

function DecisionResult({ payload }: { payload: Record<string, any> }) {
  const approved = payload.status === "approved";
  return (
    <div className={`callout ${approved ? "ok" : payload.status === "expired" ? "warn" : "danger"}`}>
      <strong>
        {approved ? "Approved" : payload.status === "expired" ? "Expired" : "Rejected"}
        {payload.decided_by ? ` by ${payload.decided_by}` : ""}
      </strong>
      {payload.reason ? `: ${payload.reason}` : ""}
    </div>
  );
}

function DecisionForm({ incidentId, approvalId, onDecided }: { incidentId: string; approvalId: string; onDecided: () => void }) {
  const [name, setName] = useState(() => localStorage.getItem(NAME_KEY) ?? "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: "approve" | "reject") {
    if (decision === "reject" && !reason.trim()) {
      setError("Say why you’re rejecting it. The agent puts this in the report.");
      return;
    }
    setBusy(decision);
    setError(null);
    const who = name.trim() || "engineer";
    localStorage.setItem(NAME_KEY, who);
    try {
      await api.decide(incidentId, approvalId, decision, who, reason.trim());
      onDecided();
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409 ? `Too late: ${e.message}.` : (e as Error).message);
      setBusy(null);
    }
  }

  return (
    <div className="decision">
      <div className="field-row">
        <label>
          <span>Your name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="engineer" maxLength={100} />
        </label>
        <label className="grow">
          <span>Reason (required to reject)</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="optional when approving" maxLength={2000} />
        </label>
      </div>
      <div className="actions">
        <button className="btn primary" disabled={busy !== null} onClick={() => decide("approve")}>
          {busy === "approve" ? "Approving…" : "Approve and run"}
        </button>
        <button className="btn danger" disabled={busy !== null} onClick={() => decide("reject")}>
          {busy === "reject" ? "Rejecting…" : "Reject"}
        </button>
      </div>
      {error && <p className="error small">{error}</p>}
    </div>
  );
}
