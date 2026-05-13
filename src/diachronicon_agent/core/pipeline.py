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
from diachronicon_agent.tools.rnc_client import build_mcp_server


@dataclass
class PipelineResult:
    run_dir: Path
    plan: QueryPlan
    examples: ExampleList
    stats: Stats
    report_path: Path | None = None


async def run_pipeline(
    construction: Construction | str,
    *,
    formula_hint: str | None = None,
    notes: str | None = None,
    config: PipelineConfig | None = None,
    on_event: Callable[[PipelineEvent], None] | None = None,
) -> PipelineResult:
    """Drive a full Diachronicon analysis run end-to-end.

    Currently exercises the retrieval half of the workflow (query planning +
    bulk retrieval + statistics). Stage analysis, consolidation, pinning and
    rendering will land in subsequent revisions; the public signature is
    designed to remain stable as those arrive."""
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

    plan = await run_step1(
        construction=construction, server=server, config=config, bus=bus
    )
    run_dir.save_json("query_plan", plan)

    examples, stats = await run_step2(
        plan=plan, server=server, config=config, bus=bus
    )
    run_dir.save_json("examples", examples)
    run_dir.save_json("stats", stats)

    return PipelineResult(run_dir=run_dir.path, plan=plan, examples=examples, stats=stats)


def _frozen_config_view(config: PipelineConfig) -> dict:
    """A lossless snapshot of the config that does not leak any secret value."""
    snapshot = config.model_dump(mode="json")
    snapshot["rnc_api_token"] = "<redacted>"
    return snapshot
