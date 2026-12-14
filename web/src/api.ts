// Typed access to the OnCall Copilot API. Everything goes through here.

export type Status = "investigating" | "awaiting_approval" | "remediating" | "resolved" | "escalated" | "closed";

export interface Incident {
  id: string;
  fingerprint: string;
  service: string;
  severity: string;
  status: Status;
  alert: { labels?: Record<string, string>; annotations?: Record<string, string>; startsAt?: string };
  root_cause: RootCause | null;
  proposal: Proposal | null;
  report: Report | null;
  cost_usd: number;
  created_at: string;
  updated_at: string;
}

export interface RootCause {
  category: string;
  service: string;
  summary: string;
  evidence_ids: string[];
  ruled_out?: string[];
  confidence: number;
  grounding?: string;
}

export interface Proposal {
  kind: "action" | "escalate" | "no_action";
  tool: string | null;
  args: Record<string, string>;
  rationale: string;
  expected_effect: string;
  risk: "low" | "medium" | "high";
}

export interface Report {
  title: string;
  summary: string;
  cause: string;
  evidence: string[];
  action: string;
  outcome: string;
  follow_ups: string[];
}

// The event log, as streamed over SSE. `payload` varies by type.
export interface IncidentEvent {
  incident_id: string;
  seq: number;
  type: string;
  node: string | null;
  payload: Record<string, any>;
  created_at: string;
}

export interface Scenario {
  name: string;
  alert: { labels: Record<string, string>; annotations: Record<string, string> };
}

// Only used when the server has DEMO_TOKEN set. Stored in this browser only.
const TOKEN_KEY = "oncall-demo-token";
export const getToken = () => localStorage.getItem(TOKEN_KEY) ?? "";
export const setToken = (t: string) => (t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY));

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "content-type": "application/json" };
  const token = getToken();
  if (token) headers.authorization = `Bearer ${token}`;
  const res = await fetch(path, { ...init, headers: { ...headers, ...(init.headers as Record<string, string>) } });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    throw new ApiError(res.status, detail || res.statusText);
  }
  return res.json() as Promise<T>;
}

export const api = {
  ready: () => request<{ status: string; mode: string; agent: string }>("/readyz"),
  incidents: () => request<Incident[]>("/incidents?limit=100"),
  incident: (id: string) => request<Incident>(`/incidents/${id}`),
  decide: (id: string, approvalId: string, decision: "approve" | "reject", decidedBy: string, reason: string) =>
    request<{ status: string }>(`/incidents/${id}/approvals/${approvalId}`, {
      method: "POST",
      body: JSON.stringify({ decision, decided_by: decidedBy, reason }),
    }),
  scenarios: () => request<Scenario[]>("/lab/scenarios"),
  startScenario: (name: string) =>
    request<{ incident_id: string; outcome: string }[]>(`/lab/scenarios/${name}/start`, { method: "POST" }),
  // EventSource can't send headers, so the demo token (if any) goes in the query string.
  eventsUrl: (id: string) => {
    const token = getToken();
    return `/incidents/${id}/events${token ? `?token=${encodeURIComponent(token)}` : ""}`;
  },
};
