from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_ai import Agent, PromptedOutput

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.llm.agents import build_model
from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.examples import Example, ExampleList
from diachronicon_agent.schemas.stages import FinalStage, SpecialCase
from diachronicon_agent.schemas.stats import Stats
from diachronicon_agent.steps._shared import (
    format_examples_as_md_table,
    jinja_env,
    run_structured_agent,
)
from diachronicon_agent.steps.step3_stage_analysis import StageAnalysisOutput

STEP_ID = "step5_consolidation"


class ConsolidationOutput(BaseModel):
    """Step 5 output: validated final stages plus special cases."""

    homonymy_criteria: str = Field(
        description=(
            "Refined homonymy criteria; usually a slight trim of the Step 3 "
            "version. Russian."
        ),
    )
    final_stages: list[FinalStage] = Field(
        description=(
            "Final ordered list of stages after applying the consolidation "
            "rules (sem/synt split, threshold, wordplay routing, typology "
            "validation, formula faithfulness, ordering)."
        ),
    )
    special_cases: list[SpecialCase] = Field(
        default_factory=list,
        description=(
            "Wordplay, bare-«не» negation, below-threshold variations and "
            "other observations that do not form their own stage."
        ),
    )
    reasoning_summary: str = Field(
        description=(
            "Short English summary of the consolidation decisions for the "
            "audit log. ~200 words max."
        ),
    )


def _render_system_prompt(
    *, prompts_dir: Path, config: PipelineConfig
) -> str:
    template = jinja_env(prompts_dir).get_template("step5_consolidation.md")
    return template.render(
        min_examples_for_stage=config.stages.min_examples_for_stage,
    )


def _project_supporting_examples(
    examples: ExampleList,
    stage_analysis: StageAnalysisOutput,
    extra: ExampleList | None,
) -> ExampleList:
    """Return only the examples whose ids were named by Step 3 across all
    candidate stages, plus any examples introduced by Step 4."""
    wanted_ids: set[str] = set()
    for stage in stage_analysis.candidate_stages:
        wanted_ids.update(stage.indicative_example_ids)

    by_id: dict[str, Example] = examples.by_id()
    if extra is not None:
        for ex in extra.examples:
            by_id.setdefault(ex.example_id, ex)
            wanted_ids.add(ex.example_id)

    projected = [by_id[eid] for eid in wanted_ids if eid in by_id]
    projected.sort(
        key=lambda e: (e.year if e.year is not None else 10_000, e.example_id)
    )
    return ExampleList(
        construction=examples.construction, examples=projected
    )


def _render_user_prompt(
    *,
    construction: Construction,
    stage_analysis: StageAnalysisOutput,
    supporting_examples: ExampleList,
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
    parts.append("## Draft from the prior analysis pass")
    parts.append(stage_analysis.model_dump_json(indent=2))
    parts.append("")
    parts.append("## Deterministic statistics over the merged sample")
    parts.append(stats.model_dump_json(indent=2))
    parts.append("")
    parts.append("## Supporting examples")
    parts.append(
        "Markdown table with the columns `example_id`, `corpus`, `title`, "
        "`year`, `example` (the `example_id` is a short integer; quote it "
        "as a string in any `indicative_example_ids` you carry over). "
        "Only the examples referenced by the draft's "
        "`indicative_example_ids` (plus any added by the targeted "
        "follow-up retrieval) are reproduced here — the full sample is "
        "not. Inspect these texts to (i) verify wordplay or bare-«не» "
        "flags from the draft, (ii) keep `indicative_example_ids` "
        "consistent on the final stages, and (iii) carry out the "
        "attestation review (`first_example_id` / `last_example_id`) "
        "per the consolidation rules."
    )
    parts.append(format_examples_as_md_table(supporting_examples))
    parts.append("")
    parts.append(
        "Produce a ConsolidationOutput following the instructions above."
    )
    return "\n".join(parts)


async def run_step5(
    *,
    construction: Construction,
    stage_analysis: StageAnalysisOutput,
    examples: ExampleList,
    stats: Stats,
    config: PipelineConfig,
    bus: EventBus,
    followup_examples: ExampleList | None = None,
) -> ConsolidationOutput:
    supporting = _project_supporting_examples(
        examples, stage_analysis, followup_examples
    )

    emit(
        bus,
        "step_started",
        step_id=STEP_ID,
        candidate_count=len(stage_analysis.candidate_stages),
        supporting_example_count=len(supporting),
    )

    spec = config.models.resolve(STEP_ID)  # type: ignore[arg-type]
    built = build_model(spec, config=config)

    system_prompt = _render_system_prompt(
        prompts_dir=config.prompts_dir, config=config
    )
    user_prompt = _render_user_prompt(
        construction=construction,
        stage_analysis=stage_analysis,
        supporting_examples=supporting,
        stats=stats,
    )

    emit(
        bus,
        "prompt_built",
        step_id=STEP_ID,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=f"{spec.service}:{spec.model}",
    )

    agent: Agent[None, ConsolidationOutput] = Agent(
        built.model,
        system_prompt=system_prompt,
        output_type=PromptedOutput(ConsolidationOutput),
        model_settings=built.settings,
        output_retries=0,
    )

    outcome = await run_structured_agent(
        agent,
        user_prompt,
        bus=bus,
        step_id=STEP_ID,
        output_schema=ConsolidationOutput,
    )
    output = outcome.output
    if output is None:
        raise RuntimeError(
            "Step 5 produced no validated output "
            f"(last error: {outcome.error!r}). "
            "Inspect events.jsonl for the raw assistant content."
        )

    emit(bus, "structured_output", step_id=STEP_ID, output=output)
    emit(
        bus,
        "step_finished",
        step_id=STEP_ID,
        final_stage_count=len(output.final_stages),
        special_case_count=len(output.special_cases),
    )
    return output
