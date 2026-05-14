"""Helpers shared across LLM step modules."""
from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPServerStreamableHTTP
from pydantic_ai.messages import ModelResponse, TextPart, ThinkingPart

from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.schemas.examples import ExampleList

T = TypeVar("T", bound=BaseModel)


_WS_FLATTEN_RE = re.compile(r"\s+")


def _cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = _WS_FLATTEN_RE.sub(" ", text).strip()
    return text.replace("|", r"\|")


def format_examples_as_md_table(examples: ExampleList) -> str:
    """Render an ExampleList as a compact pipe-separated markdown table.

    Columns: ``example_id | corpus | title | year | example``. The example
    cell preserves the server's ``**…**`` highlighting; newlines inside
    cells are flattened to a single space (markdown tables are
    line-based) and pipe characters are backslash-escaped. The table is
    what the LLM sees in place of the much bulkier indented-JSON dump."""
    if not examples.examples:
        return "_no examples_"
    lines = [
        "| example_id | corpus | title | year | example |",
        "|---|---|---|---|---|",
    ]
    for ex in examples.examples:
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(ex.example_id),
                    _cell(ex.corpus),
                    _cell(ex.title or ""),
                    _cell(ex.year) if ex.year is not None else "",
                    _cell(ex.text),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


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
    could not validate even after the local sanitiser ran; in that case
    ``error`` carries the exception and the raw assistant content already
    lives in ``events.jsonl`` as ``model_chunk`` events."""

    output: T | None
    usage: dict[str, Any] | None
    error: Exception | None


async def run_structured_agent(
    agent: Agent[Any, T],
    user_prompt: str,
    *,
    bus: EventBus,
    step_id: str,
    output_schema: type[T] | None = None,
) -> AgentRunOutcome[T]:
    """Execute one structured-output agent run, streaming every model
    response part (text, thinking) into the event bus.

    The raw assistant content is always recorded as ``model_chunk`` events
    before the output schema validates anything, so an audit of a failed
    run can replay exactly what the model said. When validation fails and
    an ``output_schema`` is supplied, the helper makes one *local*
    recovery attempt over the captured text — stripping code fences,
    trailing punctuation, balancing braces — without re-calling the model.
    The recovery is signalled via an ``info`` event so it shows up in the
    audit log."""
    output: T | None = None
    error: Exception | None = None
    usage: dict[str, Any] | None = None
    text_parts: list[str] = []

    try:
        async with agent.iter(user_prompt) as agent_run:
            async for node in agent_run:
                _emit_response_parts(bus, step_id, node, text_parts)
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

    if output is None and output_schema is not None and text_parts:
        recovered = _try_recover_structured_output(
            text_parts[-1], output_schema
        )
        if recovered is not None:
            output, recovery_kind = recovered
            error = None
            emit(
                bus,
                "info",
                step_id=step_id,
                phase="recovery",
                recovery=recovery_kind,
            )

    if usage is not None:
        emit(bus, "model_finished", step_id=step_id, usage=usage)
    return AgentRunOutcome(output=output, usage=usage, error=error)


def _try_recover_structured_output(
    raw_text: str, schema: type[T]
) -> tuple[T, str] | None:
    """Try to validate ``raw_text`` against ``schema`` after common cleanups.

    Returns ``(output, recovery_kind)`` on success, ``None`` on failure.
    ``recovery_kind`` describes which cleanup stage produced the parse
    (``"strip"``, ``"fence"``, ``"largest_block"``)."""
    candidates: list[tuple[str, str]] = []

    stripped = raw_text.strip()
    if stripped != raw_text:
        candidates.append(("strip", stripped))

    fenced = _strip_code_fence(stripped)
    if fenced is not None and fenced != stripped:
        candidates.append(("fence", fenced))

    base = fenced if fenced is not None else stripped
    sanitised = _sanitise_json_artifacts(base)
    if sanitised != base:
        candidates.append(("sanitise", sanitised))

    block = _largest_json_object(sanitised)
    if block is not None and block != sanitised:
        candidates.append(("largest_block", block))

    for kind, candidate in candidates:
        try:
            return schema.model_validate_json(candidate), kind
        except Exception:
            continue
    return None


_FENCE_RE = re.compile(
    r"^```(?:json|JSON)?\s*\n?(?P<body>.*?)\n?```$", re.DOTALL
)


def _strip_code_fence(text: str) -> str | None:
    match = _FENCE_RE.match(text)
    return match.group("body") if match else None


def _sanitise_json_artifacts(text: str) -> str:
    out = text
    # Trailing `;` directly after the closing brace/bracket of the document.
    out = re.sub(r"([}\]])\s*;+\s*$", r"\1", out)
    # Trailing `;` inserted between a value and the next `}` or `,` — common
    # JS-flavoured artifact, e.g. `"reasoning": "...";\n}`.
    out = re.sub(r"(\"|\d|true|false|null|]|})\s*;\s*(?=[}\],])", r"\1", out)
    # Trailing commas before `}` or `]`.
    out = re.sub(r",(\s*[}\]])", r"\1", out)
    return out


_OPEN = {"{": "}", "[": "]"}


def _largest_json_object(text: str) -> str | None:
    """Slice the longest top-level ``{...}`` (or ``[...]``) span out of text.

    Useful when the model wraps the JSON in prose. We walk the string,
    track bracket depth, and return the widest balanced span."""
    best: tuple[int, int] | None = None
    stack: list[tuple[str, int]] = []
    in_string = False
    escape = False
    for i, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch in _OPEN:
            stack.append((ch, i))
        elif ch in _OPEN.values():
            if not stack:
                continue
            opener, start = stack.pop()
            if _OPEN[opener] != ch:
                continue
            if not stack:
                span = (start, i + 1)
                if best is None or (span[1] - span[0]) > (best[1] - best[0]):
                    best = span
    if best is None:
        return None
    return text[best[0]:best[1]]


def _emit_response_parts(
    bus: EventBus,
    step_id: str,
    node: Any,
    text_sink: list[str] | None = None,
) -> None:
    """Stream a single model response's parts into the bus as ``model_chunk``
    events. Thinking parts with empty content (redacted on Anthropic) are
    still emitted with ``redacted=True`` so the audit log records that the
    model *thought*, even when the text was not exposed. When ``text_sink``
    is given, every text part is also appended to it so the caller can
    attempt local recovery from the raw text without scanning events."""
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
            if text_sink is not None:
                text_sink.append(part.content)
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
