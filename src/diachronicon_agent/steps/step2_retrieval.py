from __future__ import annotations

import re

from pydantic_ai.mcp import MCPServerStreamableHTTP

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.schemas.examples import Example, ExampleList
from diachronicon_agent.schemas.query_plan import QueryPlan
from diachronicon_agent.schemas.stats import Stats
from diachronicon_agent.stats.compute import compute_stats
from diachronicon_agent.steps.retrieval import run_queries

STEP_ID = "step2_retrieval"

_WORD_RE = re.compile(r"[\wЀ-ӿ]+")


def _anchor_candidates(construction: str) -> list[str]:
    """Coarse list of anchor-component candidates: the construction's own words
    plus a handful of frequent near-homophones the user has flagged in the past
    (e.g. суд / суть). The list is intentionally small; the LLM expands it via
    the variation menu, and the deterministic counter is happy to count zeros.
    """
    base = list({w for w in _WORD_RE.findall(construction.lower()) if len(w) > 1})
    return base


async def run_step2(
    *,
    plan: QueryPlan,
    server: MCPServerStreamableHTTP,
    config: PipelineConfig,
    bus: EventBus,
) -> tuple[ExampleList, Stats, list[Example]]:
    """Run the planned queries and return the deduped sample plus the raw
    pre-dedupe retrieval list (for the audit log)."""
    emit(
        bus,
        "step_started",
        step_id=STEP_ID,
        query_count=len(plan.queries),
        construction=plan.construction,
    )

    examples, raw, corpus_volumes = await run_queries(
        server,
        plan.queries,
        construction=plan.construction,
        config=config,
        bus=bus,
        step_id=STEP_ID,
    )

    stats = compute_stats(
        examples,
        anchor_candidate_components=_anchor_candidates(plan.construction),
        gap_threshold_years=config.stages.gap_probe_threshold_years,
    )
    stats.corpus_volumes = corpus_volumes

    emit(
        bus,
        "step_finished",
        step_id=STEP_ID,
        raw_example_count=len(raw),
        total_examples=len(examples),
        gap_count=len(stats.chronological_gaps),
    )
    return examples, stats, raw
