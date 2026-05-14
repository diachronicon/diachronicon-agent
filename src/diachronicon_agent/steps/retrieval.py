from __future__ import annotations

import random
from collections import defaultdict
from time import perf_counter
from typing import Any

from pydantic_ai.mcp import MCPServerStreamableHTTP

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import EventBus, emit
from diachronicon_agent.schemas.examples import (
    Example,
    ExampleList,
    content_hash,
    parse_year,
)
from diachronicon_agent.schemas.query_plan import Query
from diachronicon_agent.tools.rnc_client import call_concordance


def hash_of(example: Example) -> str:
    """The content-stable identity for an Example, used by retrieval to
    collapse cross-corpus and re-bolded duplicates of the same passage."""
    return content_hash(
        text=example.text,
        year=example.year,
        author=example.author,
        title=example.title,
    )


def _normalise_args(args: dict[str, Any]) -> dict[str, Any]:
    """Return the args with the ``query`` wrapper present, copying defensively.

    The MCP tool expects ``{"query": {...search params...}}``. Some models emit
    the flat form; tolerate both and always produce the wrapped form."""
    wrapped: dict[str, Any] = {}
    if "query" in args and isinstance(args["query"], dict):
        wrapped["query"] = dict(args["query"])
    else:
        wrapped["query"] = {k: v for k, v in args.items() if k != "query"}
    return wrapped


def _apply_runtime_overrides(
    args: dict[str, Any], *, corpus: str, cap: int
) -> dict[str, Any]:
    out = _normalise_args(args)
    inner = out["query"]
    inner["corpus"] = corpus
    existing = inner.get("max_examples")
    if not isinstance(existing, int) or existing <= 0 or existing > cap:
        inner["max_examples"] = cap
    inner.setdefault("return_examples", True)
    return out


def _has_subcorpus_filter(args: dict[str, Any]) -> bool:
    inner = args.get("query") if isinstance(args.get("query"), dict) else args
    sub = inner.get("subcorpus") if isinstance(inner, dict) else None
    return isinstance(sub, dict) and any(v not in (None, "", [], {}) for v in sub.values())


def _corpus_volume(payload_stats: Any, *, prefer_subcorpus: bool) -> int | None:
    """Extract a corpus (or subcorpus) volume from a concordance stats block.

    We prefer ``wordUsageCount`` as a continuous size measure; ``textCount``
    is a coarser fall-back. When the query carried a ``subcorpus`` filter and
    the server reported a non-null ``subcorpStats``, that is the relevant
    volume for the slice the search actually saw."""
    if not isinstance(payload_stats, dict):
        return None
    if prefer_subcorpus:
        sub = payload_stats.get("subcorpStats")
        if isinstance(sub, dict):
            v = sub.get("wordUsageCount") or sub.get("textCount")
            if isinstance(v, int) and v > 0:
                return v
    corp = payload_stats.get("corpusStats")
    if isinstance(corp, dict):
        v = corp.get("wordUsageCount") or corp.get("textCount")
        if isinstance(v, int) and v > 0:
            return v
    return None


def _parse_concordance_payload(
    payload: dict[str, Any], *, corpus: str, query_alias: str
) -> list[Example]:
    """Flatten an MCP `concordance` payload into Example objects.

    The ``example_id`` is left blank: ids are minted by
    ``assemble_example_list`` after the content-hash dedupe has collapsed
    cross-corpus and re-bolded duplicates."""
    results = payload.get("results") or []
    examples: list[Example] = []
    for doc in results:
        metadata = doc.get("metadata") or {}
        snippets = doc.get("examples") or []
        for snippet in snippets:
            examples.append(
                Example(
                    example_id="",
                    corpus=corpus,
                    year=parse_year(metadata.get("year")),
                    year_raw=metadata.get("year"),
                    author=metadata.get("author"),
                    title=metadata.get("title"),
                    text=snippet,
                    queries=[query_alias],
                )
            )
    return examples


async def gather_examples(
    server: MCPServerStreamableHTTP,
    queries: list[Query],
    *,
    config: PipelineConfig,
    bus: EventBus,
    step_id: str,
) -> tuple[list[Example], dict[str, int]]:
    """Run every query against every configured corpus and return the raw
    flat retrieval list, with no deduplication applied.

    Each row is one ``Example`` per snippet returned by the server, with
    the ``example_id`` field left blank. The caller is expected to feed
    the list through :func:`dedupe_pool` before assembly so that the
    same passage is never counted twice — across corpora, across queries,
    or across re-bolded copies."""
    raw: list[Example] = []
    corpus_volumes: dict[str, int] = {}

    for query in queries:
        for corpus in config.corpora.allowed:
            args = _apply_runtime_overrides(
                query.args,
                corpus=corpus,
                cap=config.retrieval.max_examples_per_query,
            )
            t0 = perf_counter()
            try:
                payload = await call_concordance(server, args)
            except Exception as exc:  # noqa: BLE001
                emit(
                    bus,
                    "error",
                    step_id=step_id,
                    tool="concordance",
                    query_alias=query.alias,
                    corpus=corpus,
                    args=args,
                    message=str(exc),
                )
                continue
            duration_ms = (perf_counter() - t0) * 1000
            volume = _corpus_volume(
                payload.get("stats"),
                prefer_subcorpus=_has_subcorpus_filter(args),
            )
            if volume is not None:
                corpus_volumes[corpus] = volume
            emit(
                bus,
                "tool_call",
                step_id=step_id,
                tool="concordance",
                query_alias=query.alias,
                corpus=corpus,
                args=args,
                stats=payload.get("stats"),
                result_doc_count=len(payload.get("results") or []),
                duration_ms=duration_ms,
            )
            raw.extend(
                _parse_concordance_payload(
                    payload, corpus=corpus, query_alias=query.alias
                )
            )

    return raw, corpus_volumes


def dedupe_pool(raw: list[Example]) -> dict[str, Example]:
    """Collapse a raw retrieval list by ``content_hash``.

    First-seen wins for the surviving fields (``corpus``, ``text`` with
    its highlight markers) — there is no need to track every corpus the
    passage appeared in, and the first text is as faithful a snippet as
    the others. The set of query aliases that surfaced the passage is
    accumulated on the survivor so the audit log still records why the
    example was retrieved."""
    pool: dict[str, Example] = {}
    for ex in raw:
        h = hash_of(ex)
        prev = pool.get(h)
        if prev is None:
            pool[h] = ex
        else:
            for alias in ex.queries:
                if alias not in prev.queries:
                    prev.queries.append(alias)
    return pool


def assemble_example_list(
    pool: dict[str, Example],
    *,
    construction: str,
    corpus_volumes: dict[str, int],
    config: PipelineConfig,
    starting_id: int = 1,
) -> ExampleList:
    """Down-sample a deduped pool, sort by year, mint sequential ids.

    The ``example_id`` is the public identifier the model sees — a small
    integer rendered as a string. Ids are stable for the run: Step 4
    threads ``starting_id = max(existing_id) + 1`` so any new attestations
    it brings in get fresh ids that do not collide with the Step 2 sample."""
    sampled = balanced_downsample(
        list(pool.values()),
        corpus_volumes=corpus_volumes,
        budget=config.retrieval.max_total_examples,
        seed=config.retrieval.sampler_seed,
    )
    sampled.sort(
        key=lambda e: (e.year if e.year is not None else 10_000, hash_of(e))
    )
    for i, ex in enumerate(sampled, start=starting_id):
        ex.example_id = str(i)
    return ExampleList(construction=construction, examples=sampled)


async def run_queries(
    server: MCPServerStreamableHTTP,
    queries: list[Query],
    *,
    construction: str,
    config: PipelineConfig,
    bus: EventBus,
    step_id: str,
) -> tuple[ExampleList, list[Example], dict[str, int]]:
    """Gather, dedupe, sample, assign ids.

    Returns ``(final_list, raw_pre_dedupe, corpus_volumes)``. The raw list
    is exposed unchanged so the pipeline can write an ``examples_raw.json``
    debug dump alongside the deduped ``examples.json``."""
    raw, corpus_volumes = await gather_examples(
        server, queries, config=config, bus=bus, step_id=step_id
    )
    pool = dedupe_pool(raw)
    examples = assemble_example_list(
        pool,
        construction=construction,
        corpus_volumes=corpus_volumes,
        config=config,
    )
    return examples, raw, corpus_volumes


def balanced_downsample(
    examples: list[Example],
    *,
    corpus_volumes: dict[str, int],
    budget: int,
    seed: int,
) -> list[Example]:
    """Equal-share-with-volume-slack down-sample.

    Each corpus's initial share is ``budget / M`` where ``M`` is the number
    of corpora present in the merged sample. Corpora that have fewer hits
    than their share contribute everything they have; the unused slots become
    *slack* that is redistributed across the still-saturated corpora
    proportional to their ``wordUsageCount`` volume (so a large corpus
    absorbs spare capacity rather than starving a tiny one). Within each
    corpus the existing stratified-by-decade sampling is preserved."""
    if not examples or len(examples) <= budget:
        return examples

    by_corpus: dict[str, list[Example]] = defaultdict(list)
    for ex in examples:
        by_corpus[ex.corpus].append(ex)

    corpora = sorted(by_corpus.keys())
    m = len(corpora)
    base_share, remainder = divmod(budget, m)

    keep: dict[str, int] = {}
    slack = 0
    saturated: list[str] = []
    leftovers = remainder
    for c in corpora:
        share = base_share + (1 if leftovers > 0 else 0)
        leftovers = max(leftovers - 1, 0)
        hits = len(by_corpus[c])
        if hits <= share:
            keep[c] = hits
            slack += share - hits
        else:
            keep[c] = share
            saturated.append(c)

    if slack > 0 and saturated:
        weights = {
            c: max(int(corpus_volumes.get(c, 0) or 0), 1) for c in saturated
        }
        total_w = sum(weights.values())
        bonus = {c: (slack * weights[c]) // total_w for c in saturated}
        leftover = slack - sum(bonus.values())
        for c in sorted(saturated, key=lambda x: -weights[x]):
            if leftover <= 0:
                break
            bonus[c] += 1
            leftover -= 1
        for c in saturated:
            cap = len(by_corpus[c])
            keep[c] = min(keep[c] + bonus[c], cap)

    out: list[Example] = []
    for c in corpora:
        out.extend(
            _stratified_within_corpus(by_corpus[c], keep[c], seed=seed)
        )
    return out


def _stratified_within_corpus(
    examples: list[Example], cap: int, *, seed: int
) -> list[Example]:
    """Round-robin sample by decade within a single corpus."""
    if cap >= len(examples):
        return list(examples)
    buckets: dict[str, list[Example]] = defaultdict(list)
    for ex in examples:
        decade = "unknown" if ex.year is None else str((ex.year // 10) * 10)
        buckets[decade].append(ex)

    rng = random.Random(seed)
    for bucket in buckets.values():
        bucket.sort(key=hash_of)
        rng.shuffle(bucket)

    keys = sorted(buckets.keys())
    keep_per_bucket = {k: 0 for k in keys}
    sizes = {k: len(buckets[k]) for k in keys}
    remaining = cap
    while remaining > 0 and any(sizes[k] > keep_per_bucket[k] for k in keys):
        for k in keys:
            if remaining == 0:
                break
            if sizes[k] > keep_per_bucket[k]:
                keep_per_bucket[k] += 1
                remaining -= 1

    out: list[Example] = []
    for k in keys:
        out.extend(buckets[k][: keep_per_bucket[k]])
    return out


