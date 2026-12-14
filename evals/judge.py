"""LLM-as-judge for incident reports: graded against the scenario's reference summary and the run's own event log.

The judge sees facts from the event log (what was proposed, decided, applied and verified), so a report that claims
more than happened is marked as fabrication, not just compared for wording. Judge calls go through the gateway, so
they are budgeted, traced, and recorded or replayed like the agent's own calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from evals.scenarios import Scenario, Score
from llm.gateway import LLMGateway

PROMPT = (Path(__file__).resolve().parent / "prompts" / "judge_report.md").read_text()


class Judgement(BaseModel):
    cause_correct: bool
    action_accurate: bool
    evidence_cited: bool
    no_fabrication: bool
    score: int = Field(ge=1, le=5)
    reasons: str


def facts(score: Score) -> dict[str, Any]:
    p = score.proposal or {}
    return {
        "proposed": p.get("kind") if p.get("kind") != "action" else {"tool": p.get("tool"), "args": p.get("args")},
        "human_decision": score.decision,
        "action_applied": score.action_applied,
        "verified_healthy": score.fix_verified,
        "verification": score.verification_note,
        "final_outcome": score.outcome,
        "diagnosis": {k: (score.root_cause or {}).get(k) for k in ("category", "service", "summary")},
        # Without the evidence, the first judge marked real numbers from tool results (and the ids citing them)
        # as fabricated. Numbers and ids that appear here are facts.
        "evidence": score.evidence,
    }


async def judge_report(gateway: LLMGateway, scenario: Scenario, score: Score, report: dict[str, Any]) -> Judgement:
    user = (
        f"REFERENCE:\n{scenario.reference_summary.strip()}\n\n"
        f"FACTS:\n{json.dumps(facts(score), indent=1)}\n\n"
        f"REPORT:\n{json.dumps(report, indent=1)}"
    )
    judgement, _ = await gateway.complete_structured(
        "reasoning", [{"role": "system", "content": PROMPT}, {"role": "user", "content": user}], Judgement,
        node="judge", max_tokens=600,
    )  # fmt: skip
    return judgement
