from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, JsonlRecorder, PipelineEvent
from diachronicon_agent.core.storage import RunDirectory, slugify
from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.examples import ExampleList
from diachronicon_agent.schemas.query_plan import QueryPlan
from diachronicon_agent.schemas.stats import Stats
from diachronicon_agent.steps.step1_query_planner import run_step1
from diachronicon_agent.steps.step2_retrieval import run_step2
from diachronicon_agent.steps.step3_stage_analysis import (
    StageAnalysisOutput,
    run_step3,
)
from diachronicon_agent.steps.step4_targeted_retrieval import run_step4
from diachronicon_agent.steps.step5_consolidation import (
    ConsolidationOutput,
    run_step5,
)
from diachronicon_agent.steps.step6_render import render_report
from diachronicon_agent.tools.rnc_client import build_mcp_server


@dataclass
class PipelineResult:
    run_dir: Path
    plan: QueryPlan
    examples: ExampleList
    stats: Stats
    stage_analysis: StageAnalysisOutput | None = None
    consolidation: ConsolidationOutput | None = None
    report_path: Path | None = None


async def run_pipeline(
    construction: Construction | str,
    *,
    formula_hint: str | None = None,
    notes: str | None = None,
    config: PipelineConfig | None = None,
    on_event: Callable[[PipelineEvent], None] | None = None,
) -> PipelineResult:
    """Drive a Diachronicon analysis run end-to-end and return its artefacts.

    The function is the single public entry point for the CLI, the Gradio UI,
    and downstream integrations. The ``on_event`` callback receives every
    ``PipelineEvent`` emitted during the run; the same stream is also written
    verbatim to ``runs/<construction>/<timestamp>/events.jsonl``."""
    config = config or PipelineConfig.load()

    if isinstance(construction, str):
        construction = Construction(
            surface=construction, formula_hint=formula_hint, notes=notes
        )

    run_dir = RunDirectory(config.runs_dir, slugify(construction.surface))
    bus = EventBus()
    bus.subscribe(JsonlRecorder(run_dir.events_path))
    if on_event is not None:
        bus.subscribe(on_event)

    run_dir.save_json("config", _frozen_config_view(config))
    run_dir.save_json("construction", construction)

    if not config.mcp_url:
        raise RuntimeError(
            "MCP_URL is not configured. Set it in the .env file before running."
        )
    if not config.rnc_api_token:
        raise RuntimeError(
            "RNC_API_TOKEN is not configured. Set it in the .env file before running."
        )

    server = build_mcp_server(url=config.mcp_url, token=config.rnc_api_token)

    async with server:
        plan = await run_step1(
            construction=construction, server=server, config=config, bus=bus
        )
        run_dir.save_json("query_plan", plan)

        examples, stats, raw_examples = await run_step2(
            plan=plan, server=server, config=config, bus=bus
        )
        run_dir.save_json(
            "examples_raw",
            {
                "construction": plan.construction,
                "count": len(raw_examples),
                "examples": raw_examples,
            },
        )
        run_dir.save_json("examples", examples)
        run_dir.save_json("stats", stats)

        stage_analysis = await run_step3(
            construction=construction,
            plan=plan,
            examples=examples,
            stats=stats,
            server=server,
            config=config,
            bus=bus,
        )
        run_dir.save_json("candidate_stages", stage_analysis)
        run_dir.save_json(
            "followup_queries", {"queries": stage_analysis.followup_queries}
        )

        followup_examples: ExampleList | None = None
        if (
            config.followups.enabled
            and stage_analysis.followup_queries
        ):
            (
                examples,
                stats,
                followup_examples,
                step4_raw,
            ) = await run_step4(
                followups=stage_analysis.followup_queries,
                existing_examples=examples,
                existing_stats=stats,
                server=server,
                config=config,
                bus=bus,
            )
            run_dir.save_json(
                "examples_raw_step4",
                {
                    "construction": examples.construction,
                    "count": len(step4_raw),
                    "examples": step4_raw,
                },
            )
            run_dir.save_json("examples", examples)
            run_dir.save_json("stats", stats)
            run_dir.save_json("followup_examples", followup_examples)

    consolidation = await run_step5(
        construction=construction,
        stage_analysis=stage_analysis,
        examples=examples,
        stats=stats,
        config=config,
        bus=bus,
        followup_examples=followup_examples,
    )
    run_dir.save_json("final_stages", consolidation)

    report = render_report(
        construction=construction,
        consolidation=consolidation,
        examples=examples,
        templates_dir=config.templates_dir,
    )
    report_path = run_dir.write_text("report.md", report)

    return PipelineResult(
        run_dir=run_dir.path,
        plan=plan,
        examples=examples,
        stats=stats,
        stage_analysis=stage_analysis,
        consolidation=consolidation,
        report_path=report_path,
    )


def _frozen_config_view(config: PipelineConfig) -> dict:
    """A lossless snapshot of the config that does not leak any secret value."""
    snapshot = config.model_dump(mode="json")
    snapshot["rnc_api_token"] = "<redacted>"
    return snapshot
