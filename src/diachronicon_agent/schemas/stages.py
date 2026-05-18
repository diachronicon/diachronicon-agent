from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from diachronicon_agent.schemas.examples import ExampleRef
from diachronicon_agent.schemas.query_plan import VariationCategory

Level = Literal["Synt", "Sem", "Source"]


class StageDraft(BaseModel):
    """A diachronic stage as the model draws it up before consolidation.

    Tag values are accepted as free strings here so the consolidation step
    can validate them against the canonical Diachronicon typology and route
    off-typology entries to a follow-up question rather than crashing on a
    literal mismatch."""

    short_name: str = Field(
        description="A short, human-readable handle for the stage, e.g. 'compositional source'.",
    )
    description: str = Field(
        description="One-paragraph description of the change, in Russian, as it will appear in the report.",
    )
    formula: str = Field(
        description="Abstract construction formula reflecting *this* change, in the project's gloss notation.",
    )
    level: Level
    change_type: str = Field(
        description="The 'Type of change' tag from the typology (English, verbatim from the table).",
    )
    subtype: str | None = Field(
        default=None,
        description="The 'Subtype of change' tag from the typology (English, verbatim); None when level == 'Source'.",
    )
    relation: str = Field(
        description="Diachronic relation to other stages, e.g. 'Исходная форма' or 'Следует за № 2'.",
    )
    indicative_example_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Example ids that **directly support** this stage. List at "
            "least the minimum-examples-for-stage threshold (typically 3) "
            "when that many supporters exist in the sample; list all of "
            "them when fewer exist. Do not pad with wordplay attestations "
            "or by-coincidence hits — only genuine supporters belong here. "
            "The consolidation pass treats `len(indicative_example_ids)` "
            "as the authoritative attestation count. The `first_example_id` "
            "and `last_example_id` chosen for the stage must both appear "
            "in this list."
        ),
    )
    first_example_id: str = Field(
        description=(
            "Example id of the earliest attestation in the merged sample "
            "that genuinely illustrates *this specific change*. Must be "
            "one of `indicative_example_ids`. Skip earlier hits that turn "
            "out to be compositional homonyms, wordplay, or attestations "
            "of a different change."
        ),
    )
    last_example_id: str = Field(
        description=(
            "Example id of the latest attestation in the merged sample "
            "that illustrates this specific change. Must be one of "
            "`indicative_example_ids`. When only one supporter exists, "
            "first and last point to the same id."
        ),
    )
    attestation_comment: str = Field(
        description=(
            "One short Russian sentence motivating the first/last choice "
            "— why this id is the earliest genuine fit (and which earlier "
            "hits were skipped, if any), and the analogous note for the "
            "latest. Reused verbatim in the report's «Комментарий к "
            "примерам» field."
        ),
    )
    notes: str | None = Field(
        default=None,
        description=(
            "Free-form notes from the model: alternative orderings, "
            "uncertainty flags, and explicit hints to the consolidation "
            "pass — e.g. 'support is wordplay-only', 'reduces to bare «не» "
            "negation', 'concurrent with stage N'."
        ),
    )


class CandidateStage(StageDraft):
    """Step 3 output unit. Same shape as a draft plus an ordering index for the audit log."""

    order_index: int = Field(
        description="Stage's position in the candidate ordering proposed by Step 3.",
    )


class FollowupQuery(BaseModel):
    """A follow-up query Step 3 asks Step 4 to issue (when enabled).

    Like ``Query.args`` in the planner, the payload is opaque: it is forwarded
    to the MCP `concordance` tool as-is. We keep the rationale and category so
    the audit trail records why the cycle was triggered."""

    alias: str
    args: dict[str, Any]
    rationale: str
    source_probe: VariationCategory


class FinalStage(CandidateStage):
    """Step 5 output unit: a stage after consolidation rules have run."""

    consolidation_check: str = Field(
        description="One-sentence self-check the model produces during consolidation: does the formula encode this change?",
    )


class SpecialCase(BaseModel):
    """A non-stage entry: wordplay, negation with no structural change, etc."""

    kind: Literal["wordplay", "negation", "below_threshold", "occasional", "other"]
    description: str = Field(
        description="Russian-language description of the case, for the report's 'Особые случаи' section.",
    )
    indicative_example_ids: list[str] = Field(default_factory=list)


class StageAttestation(BaseModel):
    """Step 6 output per stage: the pinned first and last attestations."""

    stage_order_index: int
    first: ExampleRef
    last: ExampleRef
    justification: str = Field(
        description="One-sentence rationale tying the chosen examples to the stage's change.",
    )
