import type { Report } from "../api";

export function ReportCard({ report }: { report: Report }) {
  return (
    <section className="card report">
      <h2 className="card-title">Incident report</h2>
      <h3>{report.title}</h3>
      <p>{report.summary}</p>
      <dl>
        <dt>Cause</dt>
        <dd>{report.cause}</dd>
        <dt>Action</dt>
        <dd>{report.action}</dd>
        <dt>Outcome</dt>
        <dd>{report.outcome}</dd>
      </dl>
      {report.evidence.length > 0 && (
        <>
          <h4>Evidence</h4>
          <ul className="tight">{report.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
        </>
      )}
      {report.follow_ups.length > 0 && (
        <>
          <h4>Follow-ups</h4>
          <ul className="tight">{report.follow_ups.map((f) => <li key={f}>{f}</li>)}</ul>
        </>
      )}
    </section>
  );
}
