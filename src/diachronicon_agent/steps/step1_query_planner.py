from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.mcp import MCPServerStreamableHTTP

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.llm.agents import build_model
from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.query_plan import QueryPlan
from diachronicon_agent.steps._shared import (
    concordance_input_schema,
    jinja_env,
    jsonify_schema,
    read_corpus_info,
    run_structured_agent,
)

STEP_ID = "step1_query_planner"


def _render_system_prompt(
    *,
    prompts_dir: Path,
    allowed_corpora: list[str],
    corpus_info: dict[str, str],
    concordance_schema: dict[str, Any],
    config: PipelineConfig,
) -> str:
    template = jinja_env(prompts_dir).get_template("step1_query_planner.md")
    return template.render(
        allowed_corpora=allowed_corpora,
        corpus_info=corpus_info,
        concordance_schema=jsonify_schema(concordance_schema),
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

    concordance_schema = await concordance_input_schema(server)
    corpus_info = await read_corpus_info(server, config.corpora.allowed)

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
        output_retries=0,
    )

    outcome = await run_structured_agent(
        agent,
        user_prompt,
        bus=bus,
        step_id=STEP_ID,
        output_schema=QueryPlan,
    )
    plan = outcome.output
    if plan is None:
        raise RuntimeError(
            "Step 1 produced no validated output "
            f"(last error: {outcome.error!r}). "
            "Inspect events.jsonl for the raw assistant content."
        )

    if not plan.construction:
        plan.construction = construction.surface

    emit(bus, "structured_output", step_id=STEP_ID, output=plan)
    emit(bus, "step_finished", step_id=STEP_ID, query_count=len(plan.queries))
    return plan
