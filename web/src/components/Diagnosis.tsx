import type { RootCause } from "../api";

export function Diagnosis({ rootCause: rc }: { rootCause: RootCause }) {
  const pct = Math.round(rc.confidence * 100);
  return (
    <section className="card">
      <div className="card-title-row">
        <h2 className="card-title">Diagnosis</h2>
        <span className="muted small">{rc.category.replaceAll("_", " ")} · {rc.service}</span>
      </div>
      <p>{rc.summary}</p>
      <div className="confidence" title={`confidence ${pct}%`}>
        <span className="muted small">Confidence</span>
        <span className="bar"><span style={{ width: `${pct}%` }} /></span>
        <span className="small">{pct}%</span>
      </div>
      {rc.evidence_ids.length > 0 && (
        <p className="small">
          <span className="muted">Evidence: </span>
          {rc.evidence_ids.map((ev) => (
            <a key={ev} className="ev-link" href={`#${location.hash.slice(1)}`} onClick={(e) => { e.preventDefault(); scrollToEvidence(ev); }}>
              {ev}
            </a>
          ))}
        </p>
      )}
      {rc.ruled_out && rc.ruled_out.length > 0 && (
        <div className="small">
          <span className="muted">Ruled out:</span>
          <ul className="tight">{rc.ruled_out.map((r) => <li key={r}>{r}</li>)}</ul>
        </div>
      )}
    </section>
  );
}

function scrollToEvidence(id: string) {
  const el = document.getElementById(`evidence-${id}`);
  if (!el) return;
  if (el instanceof HTMLDetailsElement) el.open = true;
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.add("flash");
  setTimeout(() => el.classList.remove("flash"), 1200);
}
