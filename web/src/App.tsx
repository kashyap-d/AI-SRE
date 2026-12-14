import { useEffect, useState } from "react";
import { api, ApiError, getToken, setToken } from "./api";
import { useIncidents, useRoute } from "./hooks";
import { IncidentList } from "./components/IncidentList";
import { IncidentView } from "./components/IncidentView";
import { LabPanel } from "./components/LabPanel";

export function App() {
  const [selected, select] = useRoute();
  const { incidents, error, refresh } = useIncidents();
  const [ready, setReady] = useState<{ mode: string; agent: string } | null>(null);

  useEffect(() => {
    api.ready().then(setReady, () => setReady(null));
  }, []);

  const needsToken = error instanceof ApiError && error.status === 401;

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#">
          <span className="brand-mark" aria-hidden>◆</span> OnCall Copilot
        </a>
        <div className="topbar-right">
          {ready && (
            <span className="chip" title="APP_MODE / AGENT_MODE on the server">
              {ready.mode} · {ready.agent}
            </span>
          )}
          <TokenButton onChange={refresh} />
        </div>
      </header>

      <div className={`layout ${selected ? "has-selection" : ""}`}>
        <aside className="sidebar">
          {ready?.mode === "lab" && <LabPanel onStarted={(id) => { refresh(); select(id); }} />}
          {needsToken ? (
            <div className="card notice">This server needs a demo token. Use the “Token” button above.</div>
          ) : error ? (
            <div className="card notice error">Can’t reach the API: {error.message}</div>
          ) : (
            <IncidentList incidents={incidents} selected={selected} onSelect={select} />
          )}
        </aside>
        <main className="main">
          {selected ? (
            <IncidentView key={selected} id={selected} onBack={() => select(null)} onChanged={refresh} />
          ) : (
            <EmptyState lab={ready?.mode === "lab"} />
          )}
        </main>
      </div>
    </div>
  );
}

function EmptyState({ lab }: { lab: boolean }) {
  return (
    <div className="empty">
      <h1>Pick an incident</h1>
      <p>
        Each incident shows the agent’s investigation as it happens: the tools it called, what it concluded,
        and the fix it wants to make. Nothing changes in production until someone approves it here.
      </p>
      {lab && <p className="muted">In lab mode you can start a replayed scenario from the panel on the left.</p>}
    </div>
  );
}

function TokenButton({ onChange }: { onChange: () => void }) {
  const [has, setHas] = useState(Boolean(getToken()));
  return (
    <button
      className="btn ghost small"
      onClick={() => {
        const t = window.prompt(has ? "Demo token (leave empty to clear)" : "Demo token", "");
        if (t === null) return;
        setToken(t.trim());
        setHas(Boolean(t.trim()));
        onChange();
      }}
    >
      {has ? "Token ✓" : "Token"}
    </button>
  );
}
