from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Iterable

from diachronicon_agent.schemas.examples import ExampleList
from diachronicon_agent.schemas.stats import (
    ChronologicalGap,
    Stats,
    TokenFrequency,
    YearHistogram,
)

_HIGHLIGHT_RE = re.compile(r"\*\*(.+?)\*\*")
_WORD_RE = re.compile(r"[\wЀ-ӿ]+")
_STOP_LATIN = {"the", "a", "an", "of", "to", "in", "and", "or", "for"}
_STOP_CYR = {
    "и", "в", "не", "на", "что", "он", "она", "оно", "с", "со", "по", "из",
    "у", "от", "до", "к", "о", "об", "за", "при", "над", "под", "же", "бы",
    "ли", "как", "то", "это", "так", "там", "тут", "там", "ну", "да", "нет",
    "а", "но", "или", "ещё", "уж", "уже",
}


def _normalize(token: str) -> str:
    return unicodedata.normalize("NFKC", token).casefold()


def year_histogram(examples: ExampleList) -> YearHistogram:
    counts: Counter[str] = Counter()
    years: list[int] = []
    for ex in examples.examples:
        if ex.year is None:
            counts["unknown"] += 1
            continue
        decade = (ex.year // 10) * 10
        counts[str(decade)] += 1
        years.append(ex.year)
    return YearHistogram(
        counts=dict(sorted(counts.items())),
        earliest_year=min(years) if years else None,
        latest_year=max(years) if years else None,
    )


def chronological_gaps(
    examples: ExampleList, *, threshold_years: int
) -> list[ChronologicalGap]:
    years = sorted({ex.year for ex in examples.examples if ex.year is not None})
    gaps: list[ChronologicalGap] = []
    for prev, cur in zip(years, years[1:]):
        width = cur - prev
        if width > threshold_years:
            gaps.append(ChronologicalGap(start_year=prev, end_year=cur, width_years=width))
    return gaps


def anchor_component_frequency(
    examples: ExampleList, candidate_components: Iterable[str], *, top_k: int = 20
) -> list[TokenFrequency]:
    """Count how often each candidate component appears in the highlighted matches.

    This is the statistic that surfaces folk-etymological replacements such as
    «суд» ↔ «суть» — give it the lemmas the planner thinks the anchor is built
    from (plus any near-homophones worth checking) and any near-miss surfaces."""
    total = len(examples)
    if total == 0:
        return []

    candidates = [(_normalize(c), c) for c in candidate_components]
    if not candidates:
        return []

    counts: Counter[str] = Counter()
    seen_keys = set()
    for cand_norm, cand_raw in candidates:
        if cand_norm in seen_keys:
            continue
        seen_keys.add(cand_norm)
        counts[cand_raw] = 0

    for ex in examples.examples:
        highlighted = " ".join(_HIGHLIGHT_RE.findall(ex.text))
        if not highlighted:
            highlighted = ex.text
        present = {
            _normalize(t)
            for t in _WORD_RE.findall(highlighted)
        }
        for cand_norm, cand_raw in candidates:
            if cand_norm in present:
                counts[cand_raw] += 1

    rows = sorted(counts.items(), key=lambda kv: -kv[1])[:top_k]
    return [
        TokenFrequency(form=form, count=count, share=(count / total) if total else 0.0)
        for form, count in rows
    ]


def flanking_unigrams(
    examples: ExampleList, *, side: str, window: int = 3, top_k: int = 20
) -> list[TokenFrequency]:
    """Top unigrams in a small window just outside the highlighted anchor."""
    counts: Counter[str] = Counter()
    for ex in examples.examples:
        for match in _HIGHLIGHT_RE.finditer(ex.text):
            if side == "left":
                window_text = ex.text[max(0, match.start() - 80) : match.start()]
                tokens = _WORD_RE.findall(window_text)[-window:]
            elif side == "right":
                window_text = ex.text[match.end() : match.end() + 80]
                tokens = _WORD_RE.findall(window_text)[:window]
            else:
                raise ValueError(f"unknown side: {side!r}")
            for tok in tokens:
                norm = _normalize(tok)
                if norm in _STOP_CYR or norm in _STOP_LATIN:
                    continue
                if len(norm) < 2:
                    continue
                counts[norm] += 1
    total = sum(counts.values())
    rows = counts.most_common(top_k)
    return [
        TokenFrequency(form=form, count=count, share=(count / total) if total else 0.0)
        for form, count in rows
    ]


def compute_stats(
    examples: ExampleList,
    *,
    anchor_candidate_components: Iterable[str],
    gap_threshold_years: int,
) -> Stats:
    by_corpus: Counter[str] = Counter()
    by_query: Counter[str] = Counter()
    for ex in examples.examples:
        by_corpus[ex.corpus] += 1
        for q in ex.queries:
            by_query[q] += 1
    return Stats(
        construction=examples.construction,
        total_examples=len(examples),
        by_corpus=dict(by_corpus),
        by_query=dict(by_query),
        year_histogram=year_histogram(examples),
        chronological_gaps=chronological_gaps(examples, threshold_years=gap_threshold_years),
        anchor_component_frequency=anchor_component_frequency(
            examples, anchor_candidate_components
        ),
        flanking_unigrams_left=flanking_unigrams(examples, side="left"),
        flanking_unigrams_right=flanking_unigrams(examples, side="right"),
    )
