from __future__ import annotations

from pydantic import BaseModel, Field


class Construction(BaseModel):
    """User-facing input: the construction being analysed."""

    surface: str = Field(
        description="The canonical surface form of the construction, e.g. «до лампочки»."
    )
    formula_hint: str | None = Field(
        default=None,
        description=(
            "Optional abstract construction formula the annotator already has in mind, "
            "e.g. «(NP-Dat) Cop NP-Nom/Cl до лампочки». The pipeline treats this as a "
            "hint, not as ground truth."
        ),
    )
    notes: str | None = Field(
        default=None,
        description="Free-form annotator notes passed straight through to the model.",
    )
