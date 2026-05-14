from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.mcp import MCPServerStreamableHTTP

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.llm.agents import build_model
from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.examples import ExampleList
from diachronicon_agent.schemas.query_plan import QueryPlan
from diachronicon_agent.schemas.stages import CandidateStage, FollowupQuery
from diachronicon_agent.schemas.stats import Stats
from diachronicon_agent.steps._shared import (
    concordance_input_schema,
    format_examples_as_md_table,
    jinja_env,
    jsonify_schema,
    run_structured_agent,
)

STEP_ID = "step3_stage_analysis"


class StageAnalysisOutput(BaseModel):
    """Step 3 output: draft stages plus optional follow-up queries."""

    homonymy_criteria: str = Field(
        description=(
            "Explicit syntactic and semantic criteria used to separate the "
            "target construction from any formal homonym. Empty string when "
            "no homonym applies. Russian."
        ),
    )
    candidate_stages: list[CandidateStage] = Field(
        description=(
            "Draft of the numbered list of significant changes. Each entry "
            "is one change."
        ),
    )
    followup_queries: list[FollowupQuery] = Field(
        default_factory=list,
        description=(
            "Optional targeted follow-up queries; leave empty when the "
            "sample is sufficient."
        ),
    )
    reasoning_summary: str = Field(
        description=(
            "Short English summary of the reasoning for the audit log: "
            "homonymy decision, ordering rationale, blind-spots considered, "
            "gaps flagged. ~200 words max."
        ),
    )


def _render_system_prompt(
    *,
    prompts_dir: Path,
    config: PipelineConfig,
    concordance_schema: dict[str, Any],
) -> str:
    template = jinja_env(prompts_dir).get_template("step3_stage_analysis.md")
    return template.render(
        min_examples_for_stage=config.stages.min_examples_for_stage,
        gap_threshold_years=config.stages.gap_probe_threshold_years,
        followup_max_iterations=config.followups.max_iterations,
        concordance_schema=jsonify_schema(concordance_schema),
    )


def _render_user_prompt(
    *,
    construction: Construction,
    plan: QueryPlan,
    examples: ExampleList,
    stats: Stats,
) -> str:
    parts = [f"Construction: «{construction.surface}»"]
    if construction.formula_hint:
        parts.append(
            f"Annotator's formula hint: {construction.formula_hint}"
        )
    if construction.notes:
        parts.append(f"Annotator's notes: {construction.notes}")
    parts.append("")
    parts.append("## Query plan that produced the sample")
    parts.append(plan.model_dump_json(indent=2))
    parts.append("")
    parts.append("## Deterministic statistics over the merged sample")
    parts.append(stats.model_dump_json(indent=2))
    parts.append("")
    parts.append("## Merged sample")
    parts.append(
        "Markdown table with the columns `example_id`, `corpus`, `title`, "
        "`year`, `example`. The `example_id` is a short integer; quote it "
        "as a string in `indicative_example_ids` and when referring back "
        "to specific attestations in your reasoning. The example text "
        "preserves the corpus highlight (`**…**`) around the query match."
    )
    parts.append(format_examples_as_md_table(examples))
    parts.append("")
    parts.append(
        "Produce a StageAnalysisOutput following the instructions above."
    )
    return "\n".join(parts)


async def run_step3(
    *,
    construction: Construction,
    plan: QueryPlan,
    examples: ExampleList,
    stats: Stats,
    server: MCPServerStreamableHTTP,
    config: PipelineConfig,
    bus: EventBus,
) -> StageAnalysisOutput:
    emit(
        bus,
        "step_started",
        step_id=STEP_ID,
        example_count=len(examples),
        followups_enabled=config.followups.enabled,
    )

    spec = config.models.resolve(STEP_ID)  # type: ignore[arg-type]
    built = build_model(spec, config=config)

    concordance_schema = await concordance_input_schema(server)

    system_prompt = _render_system_prompt(
        prompts_dir=config.prompts_dir,
        config=config,
        concordance_schema=concordance_schema,
    )
    user_prompt = _render_user_prompt(
        construction=construction, plan=plan, examples=examples, stats=stats
    )

    emit(
        bus,
        "prompt_built",
        step_id=STEP_ID,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=f"{spec.service}:{spec.model}",
    )

    agent: Agent[None, StageAnalysisOutput] = Agent(
        built.model,
        system_prompt=system_prompt,
        output_type=PromptedOutput(StageAnalysisOutput),
        model_settings=built.settings,
        output_retries=0,
    )

    outcome = await run_structured_agent(
        agent,
        user_prompt,
        bus=bus,
        step_id=STEP_ID,
        output_schema=StageAnalysisOutput,
    )
    output = outcome.output
    if output is None:
        raise RuntimeError(
            "Step 3 produced no validated output "
            f"(last error: {outcome.error!r}). "
            "Inspect events.jsonl for the raw assistant content."
        )

    if not config.followups.enabled:
        output.followup_queries = []

    emit(bus, "structured_output", step_id=STEP_ID, output=output)
    emit(
        bus,
        "step_finished",
        step_id=STEP_ID,
        candidate_count=len(output.candidate_stages),
        followup_count=len(output.followup_queries),
    )
    return output
