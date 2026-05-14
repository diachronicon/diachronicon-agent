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
    dedupe_pool,
    gather_examples,
    hash_of,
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


def _next_id(existing: list[Example]) -> int:
    """Smallest integer id strictly greater than any already in use."""
    used: list[int] = []
    for ex in existing:
        try:
            used.append(int(ex.example_id))
        except (TypeError, ValueError):
            continue
    return (max(used) + 1) if used else 1


def _sort_key(ex: Example) -> tuple[int, int]:
    year = ex.year if ex.year is not None else 10_000
    try:
        order = int(ex.example_id)
    except (TypeError, ValueError):
        order = 10_000_000
    return year, order


async def run_step4(
    *,
    followups: list[FollowupQuery],
    existing_examples: ExampleList,
    existing_stats: Stats,
    server: MCPServerStreamableHTTP,
    config: PipelineConfig,
    bus: EventBus,
) -> tuple[ExampleList, Stats, ExampleList, list[Example]]:
    """Run the follow-up queries and weave their results into the run.

    Returns ``(merged, stats, followup_examples, raw)`` where:

    - ``merged`` is the union of the Step 2 sample with the genuinely new
      attestations the follow-up surfaced. No further down-sampling — the
      Step 2 ids stay fixed, so any references the analysis pass made into
      the sample remain valid.
    - ``stats`` is recomputed over ``merged``.
    - ``followup_examples`` is **every** passage the follow-up queries
      surfaced, with its example_id already resolved. Passages that turn
      out to be content-equivalent to a Step 2 attestation keep that
      earlier id; passages that are genuinely new get fresh ids minted
      from ``max(existing_id) + 1``. Step 5 sees this list directly (the
      Step 2 sample is not handed to Step 5), so an example that *both*
      Step 2 and Step 4 retrieved deliberately appears here too — the
      consolidation pass needs it to read the supporting text."""

    emit(
        bus,
        "step_started",
        step_id=STEP_ID,
        followup_count=len(followups),
        existing_example_count=len(existing_examples),
    )

    queries = [_to_query(f) for f in followups]
    raw, new_volumes = await gather_examples(
        server, queries, config=config, bus=bus, step_id=STEP_ID
    )
    step4_pool = dedupe_pool(raw)

    existing_by_hash: dict[str, Example] = {
        hash_of(ex): ex for ex in existing_examples.examples
    }

    followup_view: list[Example] = []
    truly_new: list[Example] = []
    next_id = _next_id(existing_examples.examples)
    for h, ex in step4_pool.items():
        prior = existing_by_hash.get(h)
        if prior is not None:
            for alias in ex.queries:
                if alias not in prior.queries:
                    prior.queries.append(alias)
            followup_view.append(prior)
        else:
            ex.example_id = str(next_id)
            next_id += 1
            followup_view.append(ex)
            truly_new.append(ex)

    merged_examples = list(existing_examples.examples) + truly_new
    merged_examples.sort(key=_sort_key)
    merged = ExampleList(
        construction=existing_examples.construction,
        examples=merged_examples,
    )

    merged_volumes = dict(existing_stats.corpus_volumes)
    for corpus, vol in new_volumes.items():
        merged_volumes[corpus] = vol

    stats = compute_stats(
        merged,
        anchor_candidate_components=_anchor_candidates(merged.construction),
        gap_threshold_years=config.stages.gap_probe_threshold_years,
    )
    stats.corpus_volumes = merged_volumes

    followup_view.sort(key=_sort_key)
    followup_examples = ExampleList(
        construction=existing_examples.construction,
        examples=followup_view,
    )

    emit(
        bus,
        "step_finished",
        step_id=STEP_ID,
        raw_example_count=len(raw),
        followup_example_count=len(followup_view),
        new_example_count=len(truly_new),
        merged_example_count=len(merged),
        gap_count=len(stats.chronological_gaps),
    )
    return merged, stats, followup_examples, raw
