from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


class RenderedReport(BaseModel):
    """Final Russian-language Markdown report plus its on-disk path."""

    markdown: str = Field(description="The full report in Markdown, in Russian.")
    path: Path = Field(description="Absolute path the report was written to.")
