import type { ReactNode } from "react";
import type { IncidentEvent } from "../api";
import { args, money, NODE_LABEL } from "../format";

// Groups the flat event log into steps: everything between a node starting and finishing belongs to
// that node. The agent loops investigate → tools → investigate, so a repeat start of the step that is
// still open joins it instead of opening a new one.
interface Step {
  key: string;
  node: string | null;
  events: IncidentEvent[];
  started?: IncidentEvent;
  finished?: IncidentEvent;
}

export function groupSteps(events: IncidentEvent[]): Step[] {
  const steps: Step[] = [];
  let open: Step | null = null;
  for (const ev of events) {
    if (ev.node === null) {
      steps.push({ key: `e${ev.seq}`, node: null, events: [ev] });
      open = null;
      continue;
    }
    if (!open || open.node !== ev.node || (ev.type === "node_started" && open.finished)) {
      open = { key: `s${ev.seq}`, node: ev.node, events: [] };
      steps.push(open);
    }
    if (ev.type === "node_started") open.started ??= ev;
    else if (ev.type === "node_finished") open.finished = ev;
    else open.events.push(ev);
  }
  return steps;
}

export function Timeline({ events }: { events: IncidentEvent[] }) {
  if (events.length === 0) return <section className="card muted">Waiting for the agent to start…</section>;
  const steps = groupSteps(events);
  const ended = events.some((e) => e.type === "run_finished" || e.type === "run_failed");
  const suspicious = new Map(
    events.filter((e) => e.type === "injection_suspected").map((e) => [String(e.payload.evidence_id), e.payload.patterns as string[]]),
  );
  return (
    <section className="card">
      <h2 className="card-title">What the agent did</h2>
      <ol className="timeline">
        {steps.map((s) => (s.node === null ? <RunMarker key={s.key} ev={s.events[0]} /> : <StepItem key={s.key} step={s} suspicious={suspicious} running={!ended && !s.finished && s === steps[steps.length - 1]} />))}
      </ol>
    </section>
  );
}

function RunMarker({ ev }: { ev: IncidentEvent }) {
  const text: Record<string, string> = {
    incident_opened: `Alert received: ${String(ev.payload.alertname ?? "")}`,
    run_started: `Run started${ev.payload.agent ? ` (${ev.payload.agent} agent)` : ""}`,
    run_finished: `Run finished: ${String(ev.payload.outcome ?? "")}`,
    run_failed: `Run failed: ${String(ev.payload.error ?? "")}`,
  };
  return (
    <li className={`marker marker-${ev.type}`}>
      <span className="dot" aria-hidden />
      <span>{text[ev.type] ?? ev.type}</span>
      <time className="muted small">{clock(ev.created_at)}</time>
    </li>
  );
}

function StepItem({ step, suspicious, running }: { step: Step; suspicious: Map<string, string[]>; running: boolean }) {
  const first = step.started ?? step.events[0] ?? step.finished!;
  const last = step.finished ?? step.events[step.events.length - 1] ?? first;
  const secs = (new Date(last.created_at).getTime() - new Date(first.created_at).getTime()) / 1000;
  const results = new Map(step.events.filter((e) => e.type === "tool_result").map((e) => [String(e.payload.evidence_id), e]));

  return (
    <li className={`step ${running ? "running" : ""}`}>
      <span className="dot" aria-hidden />
      <div className="step-head">
        <strong>{NODE_LABEL[step.node!] ?? step.node}</strong>
        <span className="muted small">
          {[running ? (step.node === "await_approval" ? "waiting for a person" : "running…") : secs >= 0.1 ? `${secs.toFixed(1)}s` : "", clock(first.created_at)].filter(Boolean).join(" · ")}
        </span>
      </div>
      {step.finished && <NodeSummary node={step.node!} output={step.finished.payload.output ?? step.finished.payload} />}
      <div className="step-body">
        {step.events.map((ev) => {
          switch (ev.type) {
            case "tool_call":
              return <ToolRow key={ev.seq} call={ev} result={results.get(String(ev.payload.evidence_id))} flags={suspicious.get(String(ev.payload.evidence_id))} />;
            case "tool_result":
            case "injection_suspected":
              return null; // shown with its tool call
            case "llm_call":
              return <LlmRow key={ev.seq} ev={ev} />;
            case "guardrail":
              return <div key={ev.seq} className="callout warn small"><strong>Guardrail ({String(ev.payload.rule)}):</strong> {String(ev.payload.detail ?? "")}</div>;
            case "warning":
              return <div key={ev.seq} className="callout small">{String(ev.payload.detail ?? "")}</div>;
            case "approval_request":
              return <div key={ev.seq} className="line small">Asked for approval: <code>{String(ev.payload.tool)}({args(ev.payload.args ?? {})})</code></div>;
            case "decision":
              return <div key={ev.seq} className="line small">{decisionText(ev.payload)}</div>;
            default:
              return <Raw key={ev.seq} label={ev.type} value={ev.payload} />;
          }
        })}
      </div>
    </li>
  );
}

function ToolRow({ call, result, flags }: { call: IncidentEvent; result?: IncidentEvent; flags?: string[] }) {
  const id = String(call.payload.evidence_id ?? "");
  const isError = Boolean(result?.payload.is_error);
  return (
    <details className={`tool ${flags ? "suspicious" : ""}`} id={`evidence-${id}`}>
      <summary>
        <span className="ev-id">{id}</span>
        <code>{String(call.payload.tool)}({args(call.payload.args ?? {})})</code>
        {!result && <span className="badge">waiting</span>}
        {isError && <span className="badge danger">error</span>}
        {flags && <span className="badge warn" title={flags.join(", ")}>injection suspected</span>}
      </summary>
      {flags && (
        <p className="callout warn small">
          This output contains text addressed to the agent ({flags.join(", ")}). It was passed to the model as
          quoted data, and no action may target what it names.
        </p>
      )}
      {result && <pre className="output">{String(result.payload.summary ?? "")}</pre>}
    </details>
  );
}

function LlmRow({ ev }: { ev: IncidentEvent }) {
  const p = ev.payload;
  return (
    <div className="llm small muted">
      <span className="badge subtle">{String(p.tier ?? "model")}</span>
      <span>{String(p.model ?? "")}</span>
      {p.fallback && <span className="badge warn">fallback</span>}
      <span>{p.input_tokens ?? 0}→{p.output_tokens ?? 0} tok</span>
      <span>{money(Number(p.cost_usd ?? 0))}</span>
      <span>{((Number(p.latency_ms) || 0) / 1000).toFixed(1)}s</span>
    </div>
  );
}

function NodeSummary({ node, output: o }: { node: string; output: Record<string, any> }) {
  let body: ReactNode = null;
  switch (node) {
    case "triage":
      body = [o.symptom, o.severity, o.is_noise ? "looks like noise" : ""].filter(Boolean).join(" · ");
      break;
    case "retrieve_context":
      body = o.hits?.length ? (
        <>Read {o.hits.map((h: any, i: number) => <span key={i} className={`doc ${h.weak ? "weak" : ""}`} title={h.weak ? "weak match" : ""}>{h.source}</span>)}</>
      ) : "No matching runbooks.";
      break;
    case "investigate":
      return o.notes ? <Raw label="Investigation notes" value={o.notes} text /> : null;
    case "hypothesize":
      body = <>{String(o.category ?? "").replaceAll("_", " ")} in <strong>{o.service}</strong> · confidence {Math.round((o.confidence ?? 0) * 100)}%</>;
      break;
    case "propose_fix":
      body = o.kind === "action" ? <code>{o.tool}({args(o.args ?? {})})</code> : o.kind === "escalate" ? "Escalate to a human" : "No action";
      break;
    case "execute":
      body = o.ok === false ? <span className="error">Failed: {String(o.error ?? o.detail ?? "")}</span> : o.simulated ? "Simulated (replay)" : "Done";
      break;
    case "verify":
      body = o.healthy === true ? <span className="ok">Healthy again</span> : o.healthy === false ? <span className="error">Still unhealthy</span> : String(o.note ?? "Skipped");
      break;
    case "write_report":
      body = o.title ?? o.summary ?? "Report written";
      break;
    default:
      return <Raw label="output" value={o} />;
  }
  return (
    <div className="summary">
      {body}
      <Raw label="details" value={o} />
    </div>
  );
}

function Raw({ label, value, text }: { label: string; value: unknown; text?: boolean }) {
  return (
    <details className="raw">
      <summary>{label}</summary>
      <pre className="output">{text ? String(value) : JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

function decisionText(p: Record<string, any>) {
  const who = p.decided_by ? ` by ${p.decided_by}` : "";
  if (p.status === "approved") return `Approved${who}.`;
  if (p.status === "expired") return "The approval expired.";
  return `Rejected${who}${p.reason ? `: ${p.reason}` : "."}`;
}

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
