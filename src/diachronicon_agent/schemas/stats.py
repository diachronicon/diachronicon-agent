from __future__ import annotations

from pydantic import BaseModel, Field


class YearHistogram(BaseModel):
    """Count of attested examples grouped by decade.

    Keys are decade starts (e.g. ``"1840"`` for 1840–1849); the special key
    ``"unknown"`` holds the count of examples whose year could not be parsed."""

    counts: dict[str, int] = Field(default_factory=dict)
    earliest_year: int | None = None
    latest_year: int | None = None


class ChronologicalGap(BaseModel):
    """A stretch of consecutive decades with no attestations.

    The pipeline flags any gap wider than ``stages.gap_probe_threshold_years``
    (see ``configs/pipeline.toml``) so the analysis step considers running a
    follow-up query targeting that period."""

    start_year: int
    end_year: int
    width_years: int


class TokenFrequency(BaseModel):
    """Frequency of a single component (lemma or wordform) across the sample."""

    form: str
    count: int
    share: float = Field(description="Fraction of examples containing this form, 0.0–1.0.")


class Stats(BaseModel):
    """Deterministic, language-agnostic summary stats over the merged sample."""

    construction: str
    total_examples: int
    by_corpus: dict[str, int] = Field(default_factory=dict)
    by_query: dict[str, int] = Field(default_factory=dict)
    corpus_volumes: dict[str, int] = Field(
        default_factory=dict,
        description="Per-corpus volume (wordUsageCount, or subcorpStats when a subcorpus filter is in play) as reported by the server; used by the balanced down-sampler.",
    )
    year_histogram: YearHistogram = Field(default_factory=YearHistogram)
    chronological_gaps: list[ChronologicalGap] = Field(default_factory=list)
    anchor_component_frequency: list[TokenFrequency] = Field(
        default_factory=list,
        description="Frequency of each anchor-component candidate across the sample. Surfaces folk-etymological and near-homophone replacements (e.g. суд ↔ суть).",
    )
    flanking_unigrams_left: list[TokenFrequency] = Field(
        default_factory=list,
        description="Most frequent left-context tokens within a small window of the anchor.",
    )
    flanking_unigrams_right: list[TokenFrequency] = Field(
        default_factory=list,
        description="Most frequent right-context tokens within a small window of the anchor.",
    )
