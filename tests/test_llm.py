"""LLM gateway: tier routing, fallback, cost, budgets, structured output and tracing, without real model calls.

The one real call (`test_real_model_smoke`) runs only with RUN_LLM_TESTS=1.
"""

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import litellm
import pytest
from pydantic import BaseModel, SecretStr

from app.db import create_pool
from app.settings import Settings
from llm.budget import Budget, BudgetExceeded
from llm.gateway import (
    LLMGateway,
    LLMUnavailable,
    StructuredOutputError,
    build_router,
    cost_of,
    deployments_from,
    litellm_params,
    parse_json,
)

FAST, REASON = "gemini/gemini-3.5-flash-lite", "gemini/gemini-3.8-flash"


def settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {"fast_model": FAST, "reasoning_model": REASON, "reasoning_fallback_model": FAST}
    return Settings(_env_file=None, **(base | overrides))  # type: ignore[call-arg]


class RecordingTracer:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @contextmanager
    def generation(self, name: str, **kw: Any) -> Iterator[Any]:
        record: dict[str, Any] = {"name": name, **kw, "updates": []}
        self.calls.append(record)

        class Obs:
            def update(self, **fields: Any) -> None:
                record["updates"].append(fields)

        yield Obs()

    def flush(self) -> None:
        pass


class ScriptedRouter:
    """Returns canned replies in order, like a model would, for testing the code around the router."""

    def __init__(self, *replies: str, model_id: str = "fast/primary") -> None:
        self.replies, self.model_id, self.calls = list(replies), model_id, []

    async def acompletion(self, **kw: Any) -> litellm.ModelResponse:
        self.calls.append(kw)
        resp = litellm.ModelResponse(
            model="x",
            choices=[litellm.Choices(message=litellm.Message(content=self.replies.pop(0)))],
            usage=litellm.Usage(prompt_tokens=100, completion_tokens=50, total_tokens=150),
        )
        resp._hidden_params = {"model_id": self.model_id}
        return resp


# ── configuration ────────────────────────────────────────────────────────────
def test_tiers_and_fallbacks_come_from_settings() -> None:
    ids = [d.id for d in deployments_from(settings())]
    assert ids == ["fast/primary", "reasoning/primary", "reasoning/fallback"]


def test_gemini_transport_switch() -> None:
    assert litellm_params(FAST, settings()) == {"model": FAST}
    compat = litellm_params(FAST, settings(gemini_transport="openai_compat"))
    assert compat["model"] == "openai/gemini-3.5-flash-lite" and compat["api_base"].endswith("/v1beta/openai/")
    assert compat["api_key"] == "proxy-injected"
    keyed = litellm_params(FAST, settings(gemini_transport="openai_compat", gemini_api_key=SecretStr("k")))
    assert keyed["api_key"] == "k"
    assert litellm_params("ollama/llama3", settings(gemini_transport="openai_compat")) == {"model": "ollama/llama3"}


def test_costs_use_the_model_price_list() -> None:
    assert cost_of(FAST, 1_000_000, 0) > 0
    assert cost_of("ollama/some-local-model", 1000, 1000) == 0.0, "unknown (local) models cost nothing"


def test_parse_json_tolerates_code_fences() -> None:
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}


# ── calls (LiteLLM's built-in mocking, no network) ───────────────────────────
async def test_fast_tier_call_reports_model_tokens_cost_and_traces() -> None:
    tracer = RecordingTracer()
    gw = LLMGateway(settings(), tracer=tracer)
    iid = uuid.uuid4()
    r = await gw.complete("fast", [{"role": "user", "content": "hi"}], node="triage", incident_id=None,
                          mock_response="pong")  # fmt: skip
    assert r.text == "pong" and r.model == FAST and not r.used_fallback
    assert r.cost_usd > 0 and r.input_tokens > 0
    call = tracer.calls[0]
    assert call["name"] == "llm.triage" and call["model"] == FAST and call["session_id"] is None
    assert call["updates"][-1]["usage_details"]["output"] == r.output_tokens
    traced = await LLMGateway(settings(), tracer=tracer).complete(
        "fast", [{"role": "user", "content": "x"}], incident_id=iid, mock_response="ok"
    )
    assert traced.text == "ok" and tracer.calls[-1]["session_id"] == str(iid)


async def test_reasoning_falls_back_when_primary_fails() -> None:
    gw = LLMGateway(settings(), tracer=RecordingTracer())
    r = await gw.complete("reasoning", [{"role": "user", "content": "hi"}], mock_response="from fallback",
                          mock_testing_fallbacks=True)  # fmt: skip
    assert r.used_fallback and r.model == FAST and r.text == "from fallback"


async def test_unconfigured_tier_is_a_clear_error() -> None:
    gw = LLMGateway(settings(reasoning_model=None, reasoning_fallback_model=None), tracer=RecordingTracer())
    with pytest.raises(LLMUnavailable, match="REASONING_MODEL"):
        await gw.complete("reasoning", [{"role": "user", "content": "hi"}])


async def test_provider_errors_are_traced_and_wrapped() -> None:
    tracer = RecordingTracer()
    cfg = settings(fast_fallback_model=None)
    no_retry = build_router(deployments_from(cfg), cfg, num_retries=0)  # skip real backoff in tests
    gw = LLMGateway(cfg, tracer=tracer, router=no_retry)
    with pytest.raises(LLMUnavailable):
        await gw.complete("fast", [{"role": "user", "content": "hi"}],
                          mock_response=litellm.ServiceUnavailableError("high demand", "gemini", FAST))  # fmt: skip
    assert tracer.calls[-1]["updates"][-1]["level"] == "ERROR"


# ── structured output ────────────────────────────────────────────────────────
class Triage(BaseModel):
    service: str
    is_noise: bool


async def test_structured_output_retries_once_with_the_error() -> None:
    router = ScriptedRouter('{"service": "checkout"}', '```json\n{"service": "checkout", "is_noise": false}\n```')
    gw = LLMGateway(settings(), router=router, tracer=RecordingTracer())  # type: ignore[arg-type]
    triage, results = await gw.complete_structured("fast", [{"role": "user", "content": "alert"}], Triage)
    assert triage == Triage(service="checkout", is_noise=False) and len(results) == 2
    retry_messages = router.calls[1]["messages"]
    assert "not valid" in retry_messages[-1]["content"], "the second attempt shows the model its mistake"
    rf = router.calls[0]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["name"] == "Triage", "constrained decoding is requested"


async def test_structured_output_gives_up_after_one_retry() -> None:
    gw = LLMGateway(settings(), router=ScriptedRouter("nope", "still nope"), tracer=RecordingTracer())  # type: ignore[arg-type]
    with pytest.raises(StructuredOutputError) as err:
        await gw.complete_structured("fast", [{"role": "user", "content": "alert"}], Triage)
    assert err.value.raw == "still nope"


# ── budgets ──────────────────────────────────────────────────────────────────
@pytest.mark.db
async def test_budget_charges_incidents_and_enforces_limits(db_url: str) -> None:
    pool = await create_pool(db_url)
    try:
        await pool.execute("TRUNCATE incidents CASCADE")
        iid = uuid.uuid4()
        await pool.execute(
            "INSERT INTO incidents (id, fingerprint, service, severity, status, alert) "
            "VALUES ($1, 'fp-budget', 'checkout', 'sev2', 'investigating', '{}')",
            iid,
        )
        budget = Budget(pool, per_incident_usd=0.01, daily_cap_usd=1.0)
        gw = LLMGateway(settings(), budget=budget, router=ScriptedRouter("a", "b"), tracer=RecordingTracer())  # type: ignore[arg-type]
        first = await gw.complete("fast", [{"role": "user", "content": "x"}], incident_id=iid)
        stored = await pool.fetchval("SELECT cost_usd::float8 FROM incidents WHERE id = $1", iid)
        assert stored == pytest.approx(first.cost_usd, rel=1e-3)
        await pool.execute("UPDATE incidents SET cost_usd = 0.02 WHERE id = $1", iid)
        with pytest.raises(BudgetExceeded, match="incident budget"):
            await gw.complete("fast", [{"role": "user", "content": "x"}], incident_id=iid)
        await pool.execute("UPDATE incidents SET cost_usd = 5 WHERE id = $1", iid)
        with pytest.raises(BudgetExceeded, match="daily spend cap"):
            await budget.check(None)
    finally:
        await pool.close()


# ── a real call, opt-in ──────────────────────────────────────────────────────
@pytest.mark.llm
@pytest.mark.skipif(os.environ.get("RUN_LLM_TESTS") != "1", reason="set RUN_LLM_TESTS=1 to call a real model")
async def test_real_model_smoke() -> None:
    gw = LLMGateway(Settings())
    triage, results = await gw.complete_structured(
        "fast",
        [{"role": "user", "content": "Alert: CheckoutErrorRateHigh on service checkout. Is this noise?"}],
        Triage,
        node="smoke",
    )
    assert triage.service == "checkout" and results[-1].cost_usd > 0
    gw.flush()


def test_router_has_a_circuit_breaker() -> None:
    router = build_router(deployments_from(settings()), settings())
    assert router.cooldown_time == 60 and router.allowed_fails == 1
