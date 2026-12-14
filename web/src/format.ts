import type { Status } from "./api";

export function ago(iso: string, now = Date.now()): string {
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export const money = (usd: number) => (usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`);

export const STATUS_LABEL: Record<Status, string> = {
  investigating: "Investigating",
  awaiting_approval: "Needs approval",
  remediating: "Fixing",
  resolved: "Resolved",
  escalated: "Escalated",
  closed: "Closed",
};

export const isOpen = (s: Status) => s === "investigating" || s === "awaiting_approval" || s === "remediating";

export function args(a: Record<string, unknown>): string {
  return Object.entries(a)
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(", ");
}

export const NODE_LABEL: Record<string, string> = {
  triage: "Triage",
  retrieve_context: "Runbooks",
  investigate: "Investigation",
  hypothesize: "Diagnosis",
  propose_fix: "Proposed fix",
  await_approval: "Approval",
  execute: "Fix applied",
  verify: "Verification",
  write_report: "Report",
};
