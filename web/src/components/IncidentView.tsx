import type { IncidentEvent } from "../api";
import { useIncident } from "../hooks";
import { ago, money } from "../format";
import { StatusPill } from "./StatusPill";
import { FixCard } from "./FixCard";
import { Diagnosis } from "./Diagnosis";
import { ReportCard } from "./ReportCard";
import { Timeline } from "./Timeline";

interface Props {
  id: string;
  onBack: () => void;
  onChanged: () => void;
}

export function IncidentView({ id, onBack, onChanged }: Props) {
  const { incident, events, live, error, refetch } = useIncident(id);

  if (error && !incident) return <div className="card notice error">Couldn’t load this incident: {error.message}</div>;
  if (!incident) return <div className="muted pad">Loading…</div>;

  const alert = incident.alert;
  const failed = events.find((e) => e.type === "run_failed");
  const llmCost = sumCost(events);

  return (
    <article className="incident">
      <button className="btn ghost small back" onClick={onBack}>← Incidents</button>
      <header className="incident-head">
        <div>
          <div className="eyebrow">
            {incident.service} · {incident.severity} · opened {ago(incident.created_at)}
          </div>
          <h1>{alert.labels?.alertname ?? "Alert"}</h1>
          {alert.annotations?.summary && <p className="lede">{alert.annotations.summary}</p>}
        </div>
        <div className="head-side">
          <StatusPill status={incident.status} />
          <span className="muted small" title="Model spend on this incident">
            {money(Math.max(incident.cost_usd, llmCost))} model spend
          </span>
          <span className={`live ${live ? "on" : ""}`}>{live ? "● live" : "○ idle"}</span>
        </div>
      </header>

      {failed && (
        <div className="callout danger">
          <strong>The run stopped with an error.</strong> {String(failed.payload.error ?? "")}
        </div>
      )}

      <FixCard
        incident={incident}
        events={events}
        onDecided={() => {
          refetch();
          onChanged();
        }}
      />
      {incident.root_cause && <Diagnosis rootCause={incident.root_cause} />}
      {incident.report && <ReportCard report={incident.report} />}
      <Timeline events={events} />
    </article>
  );
}

function sumCost(events: IncidentEvent[]): number {
  return events.reduce((s, e) => s + (e.type === "llm_call" ? Number(e.payload.cost_usd ?? 0) : 0), 0);
}
