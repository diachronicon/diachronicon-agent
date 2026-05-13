from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel
from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.mcp import MCPServerStreamableHTTP

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.llm.agents import build_model
from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.query_plan import QueryPlan

STEP_ID = "step1_query_planner"


def _usage_view(result: Any) -> dict[str, Any] | None:
    """Coerce the agent's usage object (a dataclass) to a plain dict."""
    if not hasattr(result, "usage"):
        return None
    usage = result.usage()
    if isinstance(usage, BaseModel):
        return usage.model_dump(mode="json")
    if dataclasses.is_dataclass(usage):
        return dataclasses.asdict(usage)
    return {"repr": repr(usage)}


async def _concordance_input_schema(server: MCPServerStreamableHTTP) -> dict[str, Any]:
    async with server:
        tools = await server.list_tools()
    for tool in tools:
        if tool.name == "concordance":
            return tool.inputSchema or {}
    raise RuntimeError("The MCP server does not expose a `concordance` tool.")


async def _read_corpus_info(server: MCPServerStreamableHTTP, codes: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    async with server:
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


def _render_system_prompt(
    *,
    prompts_dir: Path,
    allowed_corpora: list[str],
    corpus_info: dict[str, str],
    concordance_schema: dict[str, Any],
    config: PipelineConfig,
) -> str:
    env = Environment(
        loader=FileSystemLoader(str(prompts_dir)),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    template = env.get_template("step1_query_planner.md")
    return template.render(
        allowed_corpora=allowed_corpora,
        corpus_info=corpus_info,
        concordance_schema=json.dumps(concordance_schema, indent=2, ensure_ascii=False),
        max_queries=3,
        max_examples_per_query=config.retrieval.max_examples_per_query,
    )


def _render_user_prompt(construction: Construction) -> str:
    lines = [f"Construction: «{construction.surface}»"]
    if construction.formula_hint:
        lines.append(f"Annotator's formula hint: {construction.formula_hint}")
    if construction.notes:
        lines.append(f"Annotator's notes: {construction.notes}")
    lines.append("")
    lines.append("Produce a QueryPlan following the instructions above.")
    return "\n".join(lines)


async def run_step1(
    *,
    construction: Construction,
    server: MCPServerStreamableHTTP,
    config: PipelineConfig,
    bus: EventBus,
) -> QueryPlan:
    emit(bus, "step_started", step_id=STEP_ID, construction=construction.surface)

    spec = config.models.resolve(STEP_ID)  # type: ignore[arg-type]
    built = build_model(spec, config=config)

    concordance_schema = await _concordance_input_schema(server)
    corpus_info = await _read_corpus_info(server, config.corpora.allowed)

    system_prompt = _render_system_prompt(
        prompts_dir=config.prompts_dir,
        allowed_corpora=config.corpora.allowed,
        corpus_info=corpus_info,
        concordance_schema=concordance_schema,
        config=config,
    )
    user_prompt = _render_user_prompt(construction)

    emit(
        bus,
        "prompt_built",
        step_id=STEP_ID,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=f"{spec.service}:{spec.model}",
    )

    agent: Agent[None, QueryPlan] = Agent(
        built.model,
        system_prompt=system_prompt,
        output_type=PromptedOutput(QueryPlan),
        model_settings=built.settings,
    )

    result = await agent.run(user_prompt)
    plan = result.output

    if not plan.construction:
        plan.construction = construction.surface

    emit(
        bus,
        "model_finished",
        step_id=STEP_ID,
        usage=_usage_view(result),
    )
    emit(bus, "structured_output", step_id=STEP_ID, output=plan)
    emit(bus, "step_finished", step_id=STEP_ID, query_count=len(plan.queries))
    return plan
