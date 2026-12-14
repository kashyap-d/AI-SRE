import { useEffect, useState } from "react";
import { api, type Scenario } from "../api";

// Lab mode only: start a replayed scenario. The API points the fixture servers at it and fires its alert.
export function LabPanel({ onStarted }: { onStarted: (incidentId: string) => void }) {
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.scenarios().then(setScenarios, (e) => setError(String(e.message ?? e)));
  }, []);

  async function start(name: string) {
    setBusy(name);
    setError(null);
    try {
      const [result] = await api.startScenario(name);
      if (result) onStarted(result.incident_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  if (scenarios.length === 0 && !error) return null;
  return (
    <details className="card lab" open>
      <summary>
        <span className="section-title">Lab scenarios</span>
      </summary>
      <p className="muted small">Replayed incidents. Starting one fires its alert at the agent.</p>
      <ul className="scenario-list">
        {scenarios.map((s) => (
          <li key={s.name}>
            <div>
              <div className="scenario-name">{s.name}</div>
              <div className="muted small">{s.alert.annotations.summary}</div>
            </div>
            <button className="btn small" disabled={busy !== null} onClick={() => start(s.name)}>
              {busy === s.name ? "Starting…" : "Start"}
            </button>
          </li>
        ))}
      </ul>
      {error && <p className="error small">{error}</p>}
    </details>
  );
}
