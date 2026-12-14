"""Runtime configuration, read from environment variables (and a local .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Later files win: put secrets in .env.local (git-ignored), shared defaults in .env.
    model_config = SettingsConfigDict(env_file=(".env", ".env.local"), env_file_encoding="utf-8", extra="ignore")

    # "lab" enables the scenario controller and lab routes; "prod" removes them.
    app_mode: Literal["lab", "prod"] = "lab"

    # Supabase connection strings. The pooled URL (transaction mode) serves the app;
    # the session URL is used for migrations and anything that needs a stable session.
    database_url: SecretStr = SecretStr("postgresql://oncall:oncall@localhost:5432/oncall")
    database_session_url: SecretStr | None = None

    # Shared secret for the demo; sent as `Authorization: Bearer <token>`.
    demo_token: SecretStr | None = None

    @field_validator("demo_token", mode="before")
    @classmethod
    def _blank_token_means_off(cls, v: object) -> object:
        """`DEMO_TOKEN=` (as in .env.example) turns auth off. Otherwise it would demand an empty password."""
        return None if isinstance(v, str) and not v.strip() else v

    # Model tiers. Values are LiteLLM model strings, e.g. "gemini/<model>" or "ollama/<model>".
    fast_model: str | None = None
    fast_fallback_model: str | None = None
    reasoning_model: str | None = None
    reasoning_fallback_model: str | None = None

    # Gemini: "native" uses Google's API with GEMINI_API_KEY; "openai_compat" uses the OpenAI-compatible endpoint
    # (Bearer auth), which is how a key injected by a network proxy works.
    gemini_transport: Literal["native", "openai_compat"] = "native"
    gemini_api_key: SecretStr | None = None
    # Record or replay model calls (llm/cassette.py). "replay" needs no model or key: CI evals use it.
    llm_cassette: Literal["off", "record", "replay"] = "off"

    # Which agent runs incidents: "stub" (fixed script, no models) or "langgraph" (the real agent).
    agent_mode: Literal["stub", "langgraph"] = "stub"
    max_tool_calls: int = Field(8, ge=1, le=30)
    # Add finished reports to the knowledge base. Evals turn this off so one scenario's report can't leak into the next.
    index_reports: bool = True
    telemetry_mcp_url: str = "http://127.0.0.1:8101/mcp"
    changes_mcp_url: str = "http://127.0.0.1:8102/mcp"
    remediation_mcp_url: str = "http://127.0.0.1:8103/mcp"
    # After a fix: how many health checks, how far apart. Live metrics need a minute or two; replay can use 0.
    verify_attempts: int = Field(6, ge=1, le=30)
    verify_interval_s: float = Field(20.0, ge=0)

    # Spend controls (USD).
    incident_budget_usd: float = Field(0.50, gt=0)
    incident_max_llm_calls: int = Field(20, ge=1)
    incident_max_minutes: float = Field(10.0, gt=0)  # the free tier can be slow; a paid tier would use about 5
    daily_spend_cap_usd: float = Field(5.0, gt=0)

    # LLM tracing (optional).
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = Field(
        "https://cloud.langfuse.com", validation_alias=AliasChoices("LANGFUSE_HOST", "LANGFUSE_BASE_URL")
    )

    @property
    def migrations_url(self) -> str:
        url = self.database_session_url or self.database_url
        return url.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    return Settings()
