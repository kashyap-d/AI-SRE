"""The agent's tools: read-only MCP tools for investigation, each result stamped with an evidence id.

- Tools are discovered from the MCP servers at startup; only tools annotated `readOnlyHint` are offered to the
  investigation step. (Annotations are hints; the remediation server enforces its own rules in milestone 8.)
- Results are compacted to one-line JSON (indented JSON wastes tokens) and wrapped as untrusted data.
"""

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_mcp_adapters.client import MultiServerMCPClient

MAX_RESULT_CHARS = 6000  # about 1.5k tokens per tool result


@dataclass(frozen=True)
class Evidence:
    id: str  # ev_1, ev_2, ...
    tool: str
    args: dict[str, Any]
    summary: str  # compact JSON, possibly truncated
    is_error: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "tool": self.tool, "args": self.args, "summary": self.summary, "is_error": self.is_error}


class Toolbox(Protocol):
    def specs(self) -> list[dict[str, Any]]: ...  # OpenAI-style tool definitions for the model
    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]: ...  # (result text, is_error)


def compact(result: Any) -> str:
    """MCP tool results arrive as content blocks; turn them into one compact JSON string."""
    if isinstance(result, list):
        texts = [b.get("text", "") if isinstance(b, dict) else str(b) for b in result]
        result = "\n".join(texts)
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except json.JSONDecodeError:
            return str(result)[:MAX_RESULT_CHARS]
    text = json.dumps(result, separators=(",", ":"), default=str)
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + "…[truncated]"


def wrap_untrusted(evidence_id: str, tool: str, text: str, suspicious: bool = False) -> str:
    """How tool output is shown to the model: labelled as data with its evidence id, plus a warning when the
    injection detector flagged it. Closing tags inside the text are neutralised so it can't break out of the block."""
    from agent.guardrails import SUSPICIOUS_NOTE

    text = text.replace("</tool_output>", "&lt;/tool_output&gt;")
    flag = ' suspicious="true"' if suspicious else ""
    note = f"{SUSPICIOUS_NOTE}\n" if suspicious else ""
    return f'<tool_output evidence="{evidence_id}" tool="{tool}" trust="untrusted"{flag}>\n{note}{text}\n</tool_output>'


@dataclass
class MCPToolbox:
    """Read-only tools from our MCP servers (telemetry, changes)."""

    servers: dict[str, str]  # name -> streamable HTTP URL
    _tools: dict[str, BaseTool] = field(default_factory=dict)

    async def connect(self) -> "MCPToolbox":
        client = MultiServerMCPClient(
            {name: {"url": url, "transport": "streamable_http"} for name, url in self.servers.items()}
        )
        for tool in await client.get_tools():
            # langchain-mcp-adapters puts the MCP tool annotations directly in `metadata`.
            if (tool.metadata or {}).get("readOnlyHint") is True:
                self._tools[tool.name] = tool
        if not self._tools:
            raise RuntimeError(f"no read-only tools found on {list(self.servers)}")
        return self

    def specs(self) -> list[dict[str, Any]]:
        return [convert_to_openai_tool(t) for t in self._tools.values()]

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        tool = self._tools.get(name)
        if tool is None:
            return f"unknown or not permitted tool: {name}", True
        try:
            return compact(await tool.ainvoke(args)), False
        except Exception as exc:  # a bad argument or a server error is information for the model, not a crash
            return f"{type(exc).__name__}: {exc}"[:500], True
