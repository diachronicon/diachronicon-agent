from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

VariationCategory = Literal[
    "canonical_surface",
    "anchor_component_replacement",
    "anchor_component_addition",
    "anchor_component_loss",
    "subordinator_or_particle_extension",
    "polarity",
    "other",
]


class VariationProbe(BaseModel):
    """A deliberate hypothesis about one possible surface variant of the construction.

    The query planner is required to consider — and either probe or explicitly mark
    as not applicable — at least the standard categories listed in
    ``VariationCategory``. Each probe carries a docstring-style rationale so the
    audit trail records *why* it was (or was not) issued."""

    category: VariationCategory
    applicable: bool = Field(
        description="True if this variation is plausible for the construction and a query is issued.",
    )
    rationale: str = Field(
        description="One- or two-sentence justification, in English, for issuing or skipping this probe.",
    )
    query_alias: str | None = Field(
        default=None,
        description="When applicable, the alias of the query realising this probe (matches Query.alias).",
    )


class Query(BaseModel):
    """One planned RNC concordance call.

    The ``args`` payload is forwarded verbatim to the remote MCP server's
    ``concordance`` tool — we deliberately do not redeclare the server's input
    schema here, so that the canonical definition lives in exactly one place
    (the server). Pydantic AI's MCP client validates the args against the
    server-provided schema at call time."""

    alias: str = Field(
        description="Short identifier used to refer to this query throughout the run.",
    )
    args: dict[str, Any] = Field(
        description="Arguments forwarded as-is to the MCP `concordance` tool.",
    )
    rationale: str = Field(
        description="One- or two-sentence justification for issuing this query.",
    )
    source_probe: VariationCategory = Field(
        description="Which variation category this query realises.",
    )


class QueryPlan(BaseModel):
    """Step 1 output: the variation menu the planner considered plus the queries
    that were actually issued. ``queries`` is filled with what the agent ran;
    ``probes_considered`` records the planning reasoning, including skipped
    probes."""

    construction: str
    homonymy_note: str | None = Field(
        default=None,
        description="Brief note on potential homonymy the planner spotted up front.",
    )
    probes_considered: list[VariationProbe] = Field(
        default_factory=list,
        description="Complete variation menu, including probes the planner explicitly skipped.",
    )
    queries: list[Query] = Field(
        description="Queries the planner ran. Capped by the run's per-step budget.",
    )
