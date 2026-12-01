"""LLM tracing. Langfuse when keys are configured, otherwise a no-op, so tracing never breaks a run.

Following Langfuse's baseline: each model call is a `generation` with a descriptive name, the model actually used,
token usage and cost; incident runs are grouped by `session_id = incident_id`; only the relevant input is recorded.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from app.settings import Settings


class Observation(Protocol):
    def update(self, **fields: Any) -> Any: ...


class Tracer(Protocol):
    def generation(
        self, name: str, *, model: str, input: Any, metadata: dict[str, Any], session_id: str | None
    ) -> Any: ...  # a context manager yielding an Observation
    def flush(self) -> None: ...


class _NoopObservation:
    def update(self, **fields: Any) -> None:
        return None


class NoopTracer:
    @contextmanager
    def generation(
        self, name: str, *, model: str, input: Any, metadata: dict[str, Any], session_id: str | None
    ) -> Iterator[Observation]:
        yield _NoopObservation()

    def flush(self) -> None:
        return None


class LangfuseTracer:
    def __init__(self, settings: Settings) -> None:
        from langfuse import Langfuse, propagate_attributes

        assert settings.langfuse_public_key and settings.langfuse_secret_key
        self._propagate = propagate_attributes
        self.client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key.get_secret_value(),
            base_url=settings.langfuse_host,
            environment=settings.app_mode,
        )

    @contextmanager
    def generation(
        self, name: str, *, model: str, input: Any, metadata: dict[str, Any], session_id: str | None
    ) -> Iterator[Observation]:
        with (
            self._propagate(session_id=session_id) if session_id else _nullcontext(),
            self.client.start_as_current_observation(
                name=name, as_type="generation", model=model, input=input, metadata=metadata
            ) as gen,
        ):
            yield gen

    def flush(self) -> None:
        self.client.flush()


@contextmanager
def _nullcontext() -> Iterator[None]:
    yield None


def make_tracer(settings: Settings) -> Tracer:
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        return LangfuseTracer(settings)
    return NoopTracer()
