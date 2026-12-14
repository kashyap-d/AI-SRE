"""Builds the real agent for the API: Postgres checkpointer, MCP toolbox, LLM gateway with budgets."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from agent.graph import Ctx, LangGraphAgent, Remediator, build_graph
from agent.remediation import MCPRemediator
from agent.tools import MCPToolbox, Toolbox
from app.events import EventLog
from app.settings import Settings
from llm.budget import Budget
from llm.gateway import LLMGateway


@asynccontextmanager
async def checkpointer(url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """LangGraph's Postgres checkpointer on its own psycopg pool. `prepare_threshold=None` keeps it working through
    Supabase's transaction pooler, for the same reason asyncpg's statement cache is off there."""
    pool: AsyncConnectionPool = AsyncConnectionPool(
        url, open=False, max_size=5,
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
    )  # fmt: skip
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool)  # type: ignore[arg-type]
        await saver.setup()
        yield saver
    finally:
        await pool.close()


@asynccontextmanager
async def langgraph_agent(
    settings: Settings,
    pool: asyncpg.Pool,
    events: EventLog,
    *,
    toolbox: Toolbox | None = None,
    llm: LLMGateway | None = None,
    remediator: Remediator | None = None,
) -> AsyncIterator[LangGraphAgent]:
    tools = (
        toolbox
        or await MCPToolbox({"telemetry": settings.telemetry_mcp_url, "changes": settings.changes_mcp_url}).connect()
    )
    gateway = llm or LLMGateway(
        settings,
        budget=Budget(
            pool,
            settings.incident_budget_usd,
            settings.daily_spend_cap_usd,
            max_llm_calls=settings.incident_max_llm_calls,
            max_minutes=settings.incident_max_minutes,
        ),
    )
    async with checkpointer(settings.database_url.get_secret_value()) as saver:
        fixer = remediator or await MCPRemediator(settings.remediation_mcp_url).connect()
        ctx = Ctx(
            pool, events, gateway, tools, fixer, settings.max_tool_calls, index_reports=settings.index_reports,
            verify_attempts=settings.verify_attempts, verify_interval_s=settings.verify_interval_s,
        )  # fmt: skip
        try:
            yield LangGraphAgent(build_graph(saver), ctx)
        finally:
            gateway.flush()
