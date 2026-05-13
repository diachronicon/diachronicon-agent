from __future__ import annotations

import re

from pydantic_ai.mcp import MCPServerStreamableHTTP

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.schemas.examples import Example, ExampleList
from diachronicon_agent.schemas.query_plan import Query
from diachronicon_agent.schemas.stages import FollowupQuery
from diachronicon_agent.schemas.stats import Stats
from diachronicon_agent.stats.compute import compute_stats
from diachronicon_agent.steps.retrieval import (
    assemble_example_list,
    gather_examples,
)

STEP_ID = "step4_targeted_retrieval"

_WORD_RE = re.compile(r"[\wЀ-ӿ]+")


def _anchor_candidates(construction: str) -> list[str]:
    return list({w for w in _WORD_RE.findall(construction.lower()) if len(w) > 1})


def _to_query(followup: FollowupQuery) -> Query:
    return Query(
        alias=followup.alias,
        args=followup.args,
        rationale=followup.rationale,
        source_probe=followup.source_probe,
    )


async def run_step4(
    *,
    followups: list[FollowupQuery],
    existing_examples: ExampleList,
    existing_stats: Stats,
    server: MCPServerStreamableHTTP,
    config: PipelineConfig,
    bus: EventBus,
) -> tuple[ExampleList, Stats, ExampleList]:
    emit(
        bus,
        "step_started",
        step_id=STEP_ID,
        followup_count=len(followups),
        existing_example_count=len(existing_examples),
    )

    queries = [_to_query(f) for f in followups]
    new_pool, new_volumes = await gather_examples(
        server, queries, config=config, bus=bus, step_id=STEP_ID
    )

    union_pool: dict[str, Example] = {}
    for ex in existing_examples.examples:
        union_pool[ex.example_id] = ex
    for example_id, ex in new_pool.items():
        prev = union_pool.get(example_id)
        if prev is None:
            union_pool[example_id] = ex
        else:
            for alias in ex.queries:
                if alias not in prev.queries:
                    prev.queries.append(alias)

    merged_volumes = dict(existing_stats.corpus_volumes)
    for corpus, vol in new_volumes.items():
        merged_volumes[corpus] = vol

    merged = assemble_example_list(
        union_pool,
        construction=existing_examples.construction,
        corpus_volumes=merged_volumes,
        config=config,
    )

    stats = compute_stats(
        merged,
        anchor_candidate_components=_anchor_candidates(merged.construction),
        gap_threshold_years=config.stages.gap_probe_threshold_years,
    )
    stats.corpus_volumes = merged_volumes

    existing_ids = {ex.example_id for ex in existing_examples.examples}
    truly_new = [
        ex for ex in new_pool.values() if ex.example_id not in existing_ids
    ]
    truly_new.sort(
        key=lambda e: (e.year if e.year is not None else 10_000, e.example_id)
    )
    new_examples = ExampleList(
        construction=existing_examples.construction, examples=truly_new
    )

    emit(
        bus,
        "step_finished",
        step_id=STEP_ID,
        new_example_count=len(truly_new),
        merged_example_count=len(merged),
        gap_count=len(stats.chronological_gaps),
    )
    return merged, stats, new_examples


