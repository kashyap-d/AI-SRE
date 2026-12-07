"""Shared pieces for our MCP servers: service names, time windows, query guards and replay fixtures.

Replay fixtures let the servers answer from recorded (or, for now, hand-written) responses instead of
the live OpenTelemetry Demo. The tools' interface is identical in both modes, so the agent can't tell.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel

# Services in the OpenTelemetry Demo, plus the infrastructure they depend on.
KnownService = Literal[
    "frontend", "frontend-proxy", "checkout", "payment", "cart", "product-catalog", "recommendation", "ad",
    "currency", "shipping", "quote", "email", "accounting", "fraud-detection", "image-provider",
    "load-generator", "kafka", "valkey-cart", "postgresql",
]  # fmt: skip

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURES = REPO_ROOT / "evals" / "fixtures"


class ToolResult(BaseModel):
    """Fields every tool result carries, so the agent and the evals can tell real data from replayed data."""

    synthetic: bool = False  # true when the data is hand-written rather than recorded from the demo
    fixture_miss: bool = False  # true when replay had no recording for this exact query
    note: str | None = None


_WINDOW = re.compile(r"^(\d+)([smhd])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def parse_window(window: str, *, maximum: timedelta = timedelta(hours=24)) -> timedelta:
    """'15m' → 15 minutes. Rejects bad syntax and windows larger than `maximum`."""
    m = _WINDOW.match(window.strip())
    if not m:
        raise ToolError(f"invalid window {window!r}: use a number and a unit, e.g. '15m', '2h'")
    delta = timedelta(**{_UNITS[m.group(2)]: int(m.group(1))})
    if delta <= timedelta(0) or delta > maximum:
        raise ToolError(f"window {window!r} must be between 1s and {maximum}")
    return delta


# query_metrics is the escape hatch for unusual incidents. It may only read metric families an SRE
# would use for these services, so a confused (or manipulated) model can't run arbitrary heavy queries.
ALLOWED_METRIC_PREFIXES = (
    "traces_span_metrics_", "container_", "process_", "kafka_", "jvm_", "http_server_", "rpc_server_",
)  # fmt: skip
_SELECTOR = re.compile(r"([a-zA-Z_:][a-zA-Z0-9_:]*)\s*(?=\{|\[)")
_NOT_METRICS = {"by", "without", "on", "ignoring", "group_left", "group_right", "offset"}


def check_promql(promql: str) -> list[str]:
    """Validate a PromQL query against the allowlist; return the metric names it reads."""
    if len(promql) > 500:
        raise ToolError("query too long (max 500 characters)")
    metrics = [name for name in _SELECTOR.findall(promql) if name not in _NOT_METRICS]
    if not metrics:
        raise ToolError("query must select at least one metric with a {label} or [range] selector")
    if bad := [name for name in metrics if not name.startswith(ALLOWED_METRIC_PREFIXES)]:
        raise ToolError(f"metrics not allowed: {', '.join(sorted(set(bad)))}")
    return metrics


_RELATIVE = re.compile(r"^now(?:-(\d+)([smhd]))?$")


def resolve_times(value: Any, anchor: datetime) -> Any:
    """Replace 'now' / 'now-3m' strings anywhere in a fixture with real timestamps relative to `anchor`."""
    if isinstance(value, str):
        m = _RELATIVE.match(value)
        if not m:
            return value
        delta = timedelta(**{_UNITS[m.group(2)]: int(m.group(1))}) if m.group(1) else timedelta(0)
        return (anchor - delta).isoformat()
    if isinstance(value, list):
        return [resolve_times(v, anchor) for v in value]
    if isinstance(value, dict):
        return {k: resolve_times(v, anchor) for k, v in value.items()}
    return value


class FixtureStore:
    """Tool data for one scenario at a time, from `<fixtures>/<scenario>/<server>.json`.

    A fixture file has sections keyed by what a tool looks up (a service name, a trace id), plus an optional
    `defaults` section: a healthy baseline used for services the scenario doesn't mention, just as an
    unaffected service looks normal in a real incident. Anything else is a `fixture_miss`.
    """

    def __init__(self, server: str, fixtures_dir: Path = DEFAULT_FIXTURES, scenario: str | None = None) -> None:
        self.server, self.dir = server, fixtures_dir
        self.scenario: str | None = None
        self.anchor = datetime.now(UTC)
        self._data: dict[str, Any] = {}
        self.applied: list[str] = []
        if scenario:
            self.set_scenario(scenario)

    def scenarios(self) -> list[str]:
        return sorted(p.parent.name for p in self.dir.glob(f"*/{self.server}.json"))

    def set_scenario(self, scenario: str) -> None:
        path = self.dir / scenario / f"{self.server}.json"
        if not path.is_file():
            raise ValueError(f"no {self.server} fixtures for scenario {scenario!r} (have: {self.scenarios()})")
        self._data = json.loads(path.read_text())
        self.scenario = scenario
        self.anchor = datetime.now(UTC)  # replayed timestamps are relative to when the scenario started
        self.applied = []

    def apply(self, action: str) -> bool:
        """Record a remediation applied in replay mode, e.g. "rollback_change:chg_0192".

        Fixtures may define `after.<action>` overlays: how the system looks once that action has taken effect.
        Returns whether this scenario has an overlay for it (a wrong fix has none, so nothing improves).
        """
        self._require_scenario()
        self.applied.append(action)
        return action in (self._data.get("after") or {})

    @property
    def synthetic(self) -> bool:
        return bool(self._data.get("synthetic", False))

    def section(self, name: str) -> Any:
        """A whole section (e.g. the change list), with relative times resolved."""
        self._require_scenario()
        return resolve_times(self._data.get(name), self.anchor)

    def get(self, section: str, key: str) -> tuple[Any, bool]:
        """Look up `key` in `section`. Returns (value, from_defaults); value is None on a miss."""
        self._require_scenario()
        found = (self._data.get(section) or {}).get(key)
        for action in self.applied:  # overlays of applied fixes, later ones win
            overlay = ((self._data.get("after") or {}).get(action) or {}).get(section, {}).get(key)
            if overlay is not None:
                found = {**found, **overlay} if isinstance(found, dict) and isinstance(overlay, dict) else overlay
        if found is not None:
            return resolve_times(found, self.anchor), False
        default = (self._data.get("defaults") or {}).get(section)
        if default is not None:
            return resolve_times(default, self.anchor), True
        return None, False

    def _require_scenario(self) -> None:
        if self.scenario is None:
            raise ToolError("replay mode: no scenario selected")
