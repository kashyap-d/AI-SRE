"""The LLM gateway: agent steps ask for a *tier* ("fast" or "reasoning"), never a model.

- Tiers map to models in environment variables (FAST_MODEL, REASONING_MODEL, and optional *_FALLBACK_MODEL),
  so switching provider or running the model bake-off is a configuration change.
- LiteLLM's Router retries transient errors (the free tier returns 503 "high demand" and 429 quota errors) and
  then falls back to the tier's fallback model.
- Every call checks and charges the spend budget, and is traced (Langfuse when configured).
- `complete_structured` returns a validated Pydantic object, retrying once with the validation error.

Gemini transports: "native" uses Google's API with GEMINI_API_KEY; "openai_compat" uses Gemini's OpenAI-compatible
endpoint, which accepts the key as a Bearer token (that's how a proxy-injected key works in the cloud session).
Model names stay `gemini/...` either way, so pricing lookups work.
"""

import argparse
import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

import litellm
from litellm import ModelResponse
from litellm.router import Router
from pydantic import BaseModel, ValidationError

from app.settings import Settings, get_settings
from llm.budget import Budget
from llm.cassette import Cassette, CassetteMiss, request_key
from llm.tracing import Tracer, make_tracer

Tier = Literal["fast", "reasoning"]
T = TypeVar("T", bound=BaseModel)
COOLDOWN_SECONDS = 60
GEMINI_OPENAI_COMPAT = "https://generativelanguage.googleapis.com/v1beta/openai/"
litellm.suppress_debug_info = True
# Providers differ in which settings they accept (Gemini 3.x on the native API rejects `temperature`).
# Dropping unsupported settings keeps one call shape working across providers.
litellm.drop_params = True


class LLMUnavailable(Exception):
    """Every model for the tier failed after retries and fallback."""


class StructuredOutputError(Exception):
    def __init__(self, message: str, raw: str) -> None:
        super().__init__(message)
        self.raw = raw


@dataclass(frozen=True)
class Deployment:
    id: str  # e.g. "reasoning/fallback"
    tier: Tier
    model: str  # as configured, e.g. "gemini/gemini-3.8-flash"
    fallback: bool


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMResult:
    text: str
    tier: Tier
    model: str  # the model that actually answered
    used_fallback: bool
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int
    tool_calls: tuple[ToolCall, ...] = ()
    # The assistant message exactly as returned. Pass it back unchanged in the next turn: Gemini 3 attaches
    # "thought signatures" to tool calls (in `extra_content`) and rejects follow-ups that drop them.
    message: dict[str, Any] | None = None


def cost_of(model: str, input_tokens: int, output_tokens: int) -> float:
    """Price from LiteLLM's model price list; unknown models (e.g. local Ollama) cost 0."""
    try:
        cin, cout = litellm.cost_per_token(model=model, prompt_tokens=input_tokens, completion_tokens=output_tokens)
    except Exception:
        return 0.0
    return float(cin + cout)


def litellm_params(model: str, settings: Settings) -> dict[str, Any]:
    if model.startswith("gemini/") and settings.gemini_transport == "openai_compat":
        key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else "proxy-injected"
        return {"model": "openai/" + model.split("/", 1)[1], "api_base": GEMINI_OPENAI_COMPAT, "api_key": key}
    return {"model": model}  # LiteLLM reads provider keys (GEMINI_API_KEY, OPENAI_API_KEY, ...) from the env


def deployments_from(settings: Settings) -> list[Deployment]:
    found = []
    for tier, primary, fallback in (
        ("fast", settings.fast_model, settings.fast_fallback_model),
        ("reasoning", settings.reasoning_model, settings.reasoning_fallback_model),
    ):
        if primary:
            found.append(Deployment(f"{tier}/primary", tier, primary, False))  # type: ignore[arg-type]
        if fallback:
            found.append(Deployment(f"{tier}/fallback", tier, fallback, True))  # type: ignore[arg-type]
    return found


def build_router(
    deployments: list[Deployment], settings: Settings, *, num_retries: int = 1, **router_kw: Any
) -> Router:
    model_list = [
        {
            "model_name": d.id.replace("/primary", "").replace("/", "-"),  # "fast", "fast-fallback", ...
            "litellm_params": litellm_params(d.model, settings),
            "model_info": {"id": d.id},
        }
        for d in deployments
    ]
    fallbacks = [{d.tier: [f"{d.tier}-fallback"]} for d in deployments if d.fallback]
    # Circuit breaker: a model that fails is skipped for COOLDOWN_SECONDS and calls go straight to the fallback.
    # Measured on the free tier: without it each call to an overloaded model spent 90-186 s in retries first.
    router: Router = Router(
        model_list=model_list,
        fallbacks=fallbacks,
        num_retries=num_retries,
        timeout=90,
        allowed_fails=1,
        cooldown_time=COOLDOWN_SECONDS,
        **router_kw,
    )
    return router


def _json_args(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"_unparseable": raw}
    return parsed if isinstance(parsed, dict) else {"_value": parsed}


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def _recordable(r: LLMResult) -> dict[str, Any]:
    """What a replay needs, without the model's name (see llm/cassette.py)."""
    return {
        "text": r.text, "used_fallback": r.used_fallback, "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens, "cost_usd": r.cost_usd, "latency_ms": r.latency_ms,
        "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in r.tool_calls],
        "message": r.message,
    }  # fmt: skip


def parse_json(text: str) -> Any:
    return json.loads(_FENCE.sub("", text.strip()))


class LLMGateway:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        budget: Budget | None = None,
        tracer: Tracer | None = None,
        router: Router | None = None,
        cassette: Cassette | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.deployments = {d.id: d for d in deployments_from(self.settings)}
        self.router = router or build_router(list(self.deployments.values()), self.settings)
        self.budget = budget
        self.tracer = tracer or make_tracer(self.settings)
        self.cassette = cassette or Cassette(self.settings.llm_cassette)

    def _primary(self, tier: Tier) -> Deployment:
        if f"{tier}/primary" not in self.deployments:
            raise LLMUnavailable(f"no model configured for tier {tier!r}: set {tier.upper()}_MODEL")
        return self.deployments[f"{tier}/primary"]

    async def complete(
        self,
        tier: Tier,
        messages: list[dict[str, Any]],
        *,
        incident_id: UUID | None = None,
        node: str = "adhoc",
        prompt_version: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        **kw: Any,
    ) -> LLMResult:
        key = request_key(tier, messages, **kw) if self.cassette.mode != "off" else ""
        if self.cassette.mode == "replay" or (self.cassette.mode == "record" and self.cassette.has(key)):
            return await self._replay(key, tier, node, incident_id)
        primary = self._primary(tier)
        if self.budget:
            await self.budget.check(incident_id, node)
        meta = {"tier": tier, "node": node, "prompt_version": prompt_version}
        with self.tracer.generation(
            f"llm.{node}", model=primary.model, input=messages, metadata=meta,
            session_id=str(incident_id) if incident_id else None,
        ) as gen:  # fmt: skip
            started = time.perf_counter()
            try:
                resp = await self.router.acompletion(
                    model=tier, messages=cast(Any, messages), temperature=temperature, max_tokens=max_tokens, **kw
                )
            except Exception as exc:
                gen.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}"[:500])
                raise LLMUnavailable(f"{tier}: {type(exc).__name__}: {exc}") from exc
            latency_ms = int((time.perf_counter() - started) * 1000)
            if not isinstance(resp, ModelResponse):
                raise LLMUnavailable(f"{tier}: expected a complete response, got {type(resp).__name__}")
            used = self.deployments.get(str(resp._hidden_params.get("model_id", "")), primary)
            usage = resp.usage
            cost = cost_of(used.model, usage.prompt_tokens, usage.completion_tokens)
            msg = resp.choices[0].message
            text = msg.content or ""
            calls = tuple(
                ToolCall(tc.id, tc.function.name or "", _json_args(tc.function.arguments))
                for tc in (msg.tool_calls or [])
            )
            gen.update(
                output=text or [{"tool": c.name, "arguments": c.arguments} for c in calls],
                model=used.model,
                usage_details={"input": usage.prompt_tokens, "output": usage.completion_tokens},
                cost_details={"total": cost},
                metadata={**meta, "used_fallback": used.fallback, "latency_ms": latency_ms},
            )
        if self.budget:
            await self.budget.charge(incident_id, cost)
        result = LLMResult(
            text,
            tier,
            used.model,
            used.fallback,
            usage.prompt_tokens,
            usage.completion_tokens,
            cost,
            latency_ms,
            tool_calls=calls,
            message=msg.model_dump(exclude_none=True),
        )
        if self.cassette.mode == "record":
            self.cassette.save(key, node, messages, _recordable(result))
        return result

    async def _replay(self, key: str, tier: Tier, node: str, incident_id: UUID | None) -> LLMResult:
        """Answer from the cassette. Budget checks and charges still apply, so limits behave as in a real run."""
        if self.budget:
            await self.budget.check(incident_id, node)
        try:
            r = self.cassette.load(key, node)
        except CassetteMiss as exc:
            raise LLMUnavailable(str(exc)) from exc
        if self.budget:
            await self.budget.charge(incident_id, r["cost_usd"])
        return LLMResult(
            r["text"],
            tier,
            f"recorded-{tier}",
            r["used_fallback"],
            r["input_tokens"],
            r["output_tokens"],
            r["cost_usd"],
            r["latency_ms"],
            tool_calls=tuple(ToolCall(c["id"], c["name"], c["arguments"]) for c in r["tool_calls"]),
            message=r["message"],
        )

    async def complete_structured(
        self, tier: Tier, messages: list[dict[str, Any]], schema: type[T], **kw: Any
    ) -> tuple[T, list[LLMResult]]:
        """Ask for JSON matching `schema`; validate with Pydantic; on failure retry once with the error shown."""
        instruction = (
            "Respond with only a JSON object (no prose, no code fences) that matches this JSON Schema:\n"
            + json.dumps(schema.model_json_schema())
        )
        convo = [{"role": "system", "content": instruction}, *messages]
        # Constrained decoding: the provider may only produce output that fits the schema (enums included). The
        # schema also stays in the prompt for providers that ignore response_format (drop_params removes it).
        # Measured: with only json_object mode, Gemini once answered category "deploy..." twice and the run failed.
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema(), "strict": True},
        }
        results: list[LLMResult] = []
        for attempt in range(2):
            result = await self.complete(tier, convo, response_format=response_format, **kw)
            results.append(result)
            try:
                return schema.model_validate(parse_json(result.text)), results
            except (ValueError, ValidationError) as exc:
                if attempt == 1:
                    raise StructuredOutputError(f"invalid {schema.__name__} after retry: {exc}", result.text) from exc
                convo = [
                    *convo,
                    {"role": "assistant", "content": result.text},
                    {
                        "role": "user",
                        "content": f"That was not valid: {exc}. Reply with only the corrected JSON.",
                    },
                ]
        raise AssertionError("unreachable")

    def flush(self) -> None:
        self.tracer.flush()


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Send one prompt through the gateway and show what it cost.")
    parser.add_argument("prompt")
    parser.add_argument("--tier", choices=["fast", "reasoning"], default="fast")
    args = parser.parse_args()
    gw = LLMGateway()
    try:
        r = await gw.complete(args.tier, [{"role": "user", "content": args.prompt}], node="cli")
    finally:
        gw.flush()
    print(r.text)
    fb = " (fallback)" if r.used_fallback else ""
    print(f"\n[{r.model}{fb} · {r.input_tokens} in / {r.output_tokens} out · ${r.cost_usd:.6f} · {r.latency_ms} ms]")


if __name__ == "__main__":
    asyncio.run(_main())
