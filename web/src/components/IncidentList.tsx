import type { Incident } from "../api";
import { ago, isOpen } from "../format";
import { StatusPill } from "./StatusPill";

interface Props {
  incidents: Incident[] | null;
  selected: string | null;
  onSelect: (id: string) => void;
}

export function IncidentList({ incidents, selected, onSelect }: Props) {
  if (incidents === null) return <div className="muted pad">Loading incidents…</div>;
  if (incidents.length === 0) return <div className="card notice">No incidents yet. Alerts will show up here.</div>;

  const open = incidents.filter((i) => isOpen(i.status));
  const closed = incidents.filter((i) => !isOpen(i.status));
  return (
    <nav className="incident-list" aria-label="Incidents">
      {open.length > 0 && <Section title={`Open · ${open.length}`} items={open} selected={selected} onSelect={onSelect} />}
      {closed.length > 0 && <Section title="Recent" items={closed} selected={selected} onSelect={onSelect} />}
    </nav>
  );
}

function Section({ title, items, selected, onSelect }: { title: string; items: Incident[] } & Omit<Props, "incidents">) {
  return (
    <section>
      <h2 className="section-title">{title}</h2>
      <ul>
        {items.map((i) => (
          <li key={i.id}>
            <button
              className={`incident-row ${i.id === selected ? "active" : ""} ${i.status === "awaiting_approval" ? "attention" : ""}`}
              onClick={() => onSelect(i.id)}
            >
              <span className="row-top">
                <span className="service">{i.service}</span>
                <StatusPill status={i.status} />
              </span>
              <span className="row-title">{i.alert.labels?.alertname ?? "alert"}</span>
              <span className="row-meta">
                {i.severity} · {ago(i.created_at)}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
