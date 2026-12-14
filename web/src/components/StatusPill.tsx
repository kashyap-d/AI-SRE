import type { Status } from "../api";
import { STATUS_LABEL } from "../format";

export function StatusPill({ status }: { status: Status }) {
  return <span className={`pill pill-${status}`}>{STATUS_LABEL[status]}</span>;
}
