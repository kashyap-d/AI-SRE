"""Record and replay model calls, so the eval suite can run in CI without a model key, deterministically and for free.

    LLM_CASSETTE=record   reuse saved responses; call the real model for anything new and save it
    LLM_CASSETTE=replay   answer from saved responses only; a request never recorded is an error
    LLM_CASSETTE=off      normal (default)

A response is stored under a hash of the request: tier, messages, tools and response format. Anything that differs
between two runs of the same scenario is normalised first (timestamps, UUIDs, the random suffix on lab alert
fingerprints), so the same scenario asks the same questions. If code or a prompt changes what the agent asks, replay
misses and says so: that change needs a real-model run (and a re-record), which is exactly the signal CI should give.

Recording reuses what exists, so a re-record after a prompt change only calls the model for the requests that changed;
delete evals/cassettes/ to re-record everything (e.g. to evaluate new models).

Model names are not stored: replayed calls report the model as `recorded-<tier>`. Recordings are committed, and the
models under evaluation are configuration, not code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Literal

CassetteMode = Literal["off", "record", "replay"]
DEFAULT_DIR = Path(__file__).resolve().parents[1] / "evals" / "cassettes"

_VOLATILE = [
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"), "<time>"),
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), "<uuid>"),
    (re.compile(r"(lab-[a-z0-9-]+?)-[0-9a-f]{8}\b"), r"\1-<id>"),
]


class CassetteMiss(Exception):
    """Replay was asked something that was never recorded."""


def normalise(text: str) -> str:
    for pattern, repl in _VOLATILE:
        text = pattern.sub(repl, text)
    return text


def request_key(tier: str, messages: list[dict[str, Any]], **kw: Any) -> str:
    relevant = {k: kw[k] for k in ("tools", "tool_choice", "response_format") if k in kw}
    blob = normalise(json.dumps({"tier": tier, "messages": messages, **relevant}, sort_keys=True, default=str))
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


class Cassette:
    def __init__(self, mode: CassetteMode, directory: Path = DEFAULT_DIR) -> None:
        self.mode, self.dir = mode, directory

    def path(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def has(self, key: str) -> bool:
        return self.path(key).is_file()

    def load(self, key: str, node: str) -> dict[str, Any]:
        p = self.path(key)
        if not p.is_file():
            raise CassetteMiss(
                f"no recorded response for this {node} request (key {key}). The agent now asks something new: "
                "re-record with a real model (LLM_CASSETTE=record) and review the eval results."
            )
        os.utime(p)  # marks it as used, so `prune` can drop recordings no run needs any more
        return dict(json.loads(p.read_text())["response"])

    def save(self, key: str, node: str, messages: list[dict[str, Any]], response: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        last = normalise(str(messages[-1].get("content", "")))[:300] if messages else ""
        record = {"key": key, "node": node, "last_message": last, "response": response}
        self.path(key).write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")


def prune(directory: Path, since: float) -> list[Path]:
    """Delete recordings not used since `since` (a Unix time). Run right after a full pass that used everything."""
    stale = [p for p in directory.glob("*.json") if p.stat().st_mtime < since]
    for p in stale:
        p.unlink()
    return stale


def main() -> None:
    parser = argparse.ArgumentParser(description="Maintain recorded model responses.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prune", help="delete recordings not used since a time")
    p.add_argument("--since", type=float, required=True, help="Unix time, e.g. from `date +%%s` before a full pass")
    p.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args()
    removed = prune(args.dir, args.since)
    print(f"pruned {len(removed)} unused recording(s); {len(list(args.dir.glob('*.json')))} kept "
          f"({time.strftime('%H:%M:%S')})")  # fmt: skip


if __name__ == "__main__":
    main()
