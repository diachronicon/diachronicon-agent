from __future__ import annotations

import hashlib
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

_YEAR_RE = re.compile(r"(\d{4})")


def parse_year(raw: str | int | None) -> int | None:
    """Pull the earliest 4-digit year out of a raw RNC year field.

    The corpus often returns strings like ``"1825"`` but also ranges
    (``"1850-1856"``), centuries (``"XIX в."``) or noisy free-form values.
    For chronological reasoning we only need a single anchor year, and the
    earliest 4-digit run is the safest choice."""
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    match = _YEAR_RE.search(str(raw))
    return int(match.group(1)) if match else None


def make_example_id(corpus: str, metadata: dict[str, Any], text: str) -> str:
    """Stable surrogate id derived from corpus + metadata + text.

    The remote server does not expose a per-example identifier, so we mint
    one client-side. The hash is content-stable across runs, which is what
    makes dedupe between query result sets work."""
    canonical = "␟".join(
        [
            corpus,
            str(metadata.get("title") or ""),
            str(metadata.get("author") or ""),
            str(metadata.get("year") or ""),
            text,
        ]
    )
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


class Example(BaseModel):
    """One corpus attestation, merged from the MCP server's flat result list."""

    model_config = ConfigDict(extra="allow")

    example_id: str = Field(
        description="Surrogate identifier minted from the corpus + metadata + text. Stable across runs.",
    )
    corpus: str
    year: int | None = Field(
        default=None,
        description="Year parsed from the raw RNC year field; None when unparseable.",
    )
    year_raw: str | None = None
    author: str | None = None
    title: str | None = None
    text: str = Field(
        description="The example text with the server's `**…**` highlighting preserved.",
    )
    queries: list[str] = Field(
        default_factory=list,
        description="Aliases of the queries that surfaced this example (more than one after merge).",
    )

    @property
    def citation(self) -> str:
        bits = [b for b in (self.author, self.title) if b]
        head = ". ".join(bits) if bits else "Без автора"
        year_part = f" ({self.year_raw or self.year})" if (self.year_raw or self.year) else ""
        return f"{head}{year_part}"


class ExampleRef(BaseModel):
    """A short reference back to an example for use in stage attestations / reports."""

    example_id: str
    year: int | None = None
    citation: str
    excerpt: str | None = Field(
        default=None,
        description="A trimmed excerpt centred on the construction, ready for the report card.",
    )


class ExampleList(BaseModel):
    """The full merged, deduped sample handed to the analysis steps."""

    construction: str
    examples: list[Example] = Field(default_factory=list)

    def by_id(self) -> dict[str, Example]:
        return {ex.example_id: ex for ex in self.examples}

    def __len__(self) -> int:
        return len(self.examples)
