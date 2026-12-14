import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Incident, type IncidentEvent } from "./api";

// Hash routing: "#/incidents/<id>" selects an incident. No router library needed for one route.
export function useRoute(): [string | null, (id: string | null) => void] {
  const read = () => window.location.hash.match(/^#\/incidents\/([0-9a-f-]{36})$/)?.[1] ?? null;
  const [id, setId] = useState(read);
  useEffect(() => {
    const onHash = () => setId(read());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const go = useCallback((next: string | null) => {
    window.location.hash = next ? `/incidents/${next}` : "";
  }, []);
  return [id, go];
}

// Polls the incident list. Cheap (one indexed query) and keeps the list honest without a second stream.
export function useIncidents(intervalMs = 3000) {
  const [incidents, setIncidents] = useState<Incident[] | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const refresh = useCallback(async () => {
    try {
      setIncidents(await api.incidents());
      setError(null);
    } catch (e) {
      setError(e as Error);
    }
  }, []);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, intervalMs);
    return () => clearInterval(t);
  }, [refresh, intervalMs]);
  return { incidents, error, refresh };
}

const REFETCH_ON = new Set(["approval_request", "decision", "run_finished", "run_failed"]);
const REFETCH_AFTER_NODE = new Set(["hypothesize", "propose_fix", "write_report"]);
const TERMINAL = new Set(["run_finished", "run_failed"]);

// One incident: its row plus its live event log over SSE. The browser's EventSource reconnects on
// its own and sends Last-Event-ID, so the server replays only what we missed; we still drop
// duplicates by sequence number.
export function useIncident(id: string) {
  const [incident, setIncident] = useState<Incident | null>(null);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [live, setLive] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const lastSeq = useRef(0);

  const refetch = useCallback(async () => {
    try {
      setIncident(await api.incident(id));
    } catch (e) {
      setError(e as Error);
    }
  }, [id]);

  useEffect(() => {
    setIncident(null);
    setEvents([]);
    setError(null);
    lastSeq.current = 0;
    refetch();

    const source = new EventSource(api.eventsUrl(id));
    source.onopen = () => setLive(true);
    source.onerror = () => setLive(false);
    source.onmessage = (msg) => {
      const ev = JSON.parse(msg.data) as IncidentEvent;
      if (ev.seq <= lastSeq.current) return;
      lastSeq.current = ev.seq;
      setEvents((prev) => [...prev, ev]);
      if (REFETCH_ON.has(ev.type) || (ev.type === "node_finished" && REFETCH_AFTER_NODE.has(ev.node ?? ""))) {
        refetch();
      }
      if (TERMINAL.has(ev.type)) {
        // The run is over; nothing more will arrive. Close instead of holding a connection open.
        source.close();
        setLive(false);
      }
    };
    return () => source.close();
  }, [id, refetch]);

  return { incident, events, live, error, refetch };
}
