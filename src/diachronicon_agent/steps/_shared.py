"""Helpers shared across LLM step modules."""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPServerStreamableHTTP
from pydantic_ai.messages import ModelResponse, TextPart, ThinkingPart

from diachronicon_agent.core.events import EventBus, emit

T = TypeVar("T")


def usage_view(result: Any) -> dict[str, Any] | None:
    """Coerce the agent's usage object (a dataclass) to a plain dict."""
    if not hasattr(result, "usage"):
        return None
    usage = result.usage()
    if isinstance(usage, BaseModel):
        return usage.model_dump(mode="json")
    if dataclasses.is_dataclass(usage):
        return dataclasses.asdict(usage)
    return {"repr": repr(usage)}


def jinja_env(prompts_dir: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(prompts_dir)),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )


def jsonify_schema(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False)


async def concordance_input_schema(
    server: MCPServerStreamableHTTP,
) -> dict[str, Any]:
    tools = await server.list_tools()
    for tool in tools:
        if tool.name == "concordance":
            return tool.inputSchema or {}
    raise RuntimeError(
        "The MCP server does not expose a `concordance` tool."
    )


async def read_corpus_info(
    server: MCPServerStreamableHTTP, codes: list[str]
) -> dict[str, str]:
    out: dict[str, str] = {}
    for code in codes:
        try:
            content = await server.read_resource(f"rnc://{code}/info")
        except Exception:
            continue
        if isinstance(content, str):
            out[code] = content
        elif isinstance(content, list):
            out[code] = "\n".join(str(c) for c in content)
    return out


@dataclass
class AgentRunOutcome(Generic[T]):
    """The product of one Pydantic AI agent run, captured via ``agent.iter()``.

    ``output`` is None when the model produced something the output schema
    could not validate; in that case ``error`` carries the exception and the
    raw assistant content already lives in ``events.jsonl`` as
    ``model_chunk`` events."""

    output: T | None
    usage: dict[str, Any] | None
    error: Exception | None


async def run_structured_agent(
    agent: Agent[Any, T],
    user_prompt: str,
    *,
    bus: EventBus,
    step_id: str,
) -> AgentRunOutcome[T]:
    """Execute one structured-output agent run, streaming every model
    response part (text, thinking) into the event bus.

    The raw assistant content is always recorded as ``model_chunk`` events
    before the output schema validates anything, so an audit of a failed
    run can replay exactly what the model said. The caller decides what to
    do when ``outcome.output`` is ``None`` (typically: raise)."""
    output: T | None = None
    error: Exception | None = None
    usage: dict[str, Any] | None = None

    try:
        async with agent.iter(user_prompt) as agent_run:
            async for node in agent_run:
                _emit_response_parts(bus, step_id, node)
            run_result = agent_run.result
            if run_result is not None:
                usage = usage_view(run_result)
                output = run_result.output
    except Exception as exc:  # noqa: BLE001
        error = exc
        emit(
            bus,
            "error",
            step_id=step_id,
            phase="agent_iter",
            message=str(exc),
            exception_type=type(exc).__name__,
        )

    if usage is not None:
        emit(bus, "model_finished", step_id=step_id, usage=usage)
    return AgentRunOutcome(output=output, usage=usage, error=error)


def _emit_response_parts(bus: EventBus, step_id: str, node: Any) -> None:
    """Stream a single model response's parts into the bus as ``model_chunk``
    events. Thinking parts with empty content (redacted on Anthropic) are
    still emitted with ``redacted=True`` so the audit log records that the
    model *thought*, even when the text was not exposed."""
    response = getattr(node, "model_response", None)
    if response is None or not isinstance(response, ModelResponse):
        return
    for part in response.parts:
        if isinstance(part, TextPart):
            emit(
                bus,
                "model_chunk",
                step_id=step_id,
                kind="text",
                content=part.content,
            )
        elif isinstance(part, ThinkingPart):
            emit(
                bus,
                "model_chunk",
                step_id=step_id,
                kind="thinking",
                content=part.content,
                redacted=not part.content
                and getattr(part, "signature", None) is not None,
            )
