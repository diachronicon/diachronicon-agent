from __future__ import annotations

import hashlib
import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field

_YEAR_RE = re.compile(r"(\d{4})")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_WS_RE = re.compile(r"\s+")
# Every dash-class character RNC corpora interchange (hyphen-minus, hyphen,
# non-breaking hyphen, figure dash, en dash, em dash, horizontal bar, minus
# sign). The MAIN corpus uses U+2014 while PANCHRON uses U+2015 for the same
# passage; collapsing them to ascii ``-`` is what makes the content hash
# corpus-agnostic.
_DASH_RE = re.compile(r"[-‐‑‒–—―−]")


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


def _normalised_text(text: str) -> str:
    """Strip server-side highlight markers and collapse formatting noise.

    The MCP server marks the query match span with ``**…**``. The same
    passage retrieved by two different queries differs only in which span
    is bolded; once the marker is removed, the text is the same. The two
    RNC corpora also normalise the snippet differently: leading and
    interior whitespace varies, and dialogue dashes come back as either
    U+2014 (em dash, MAIN) or U+2015 (horizontal bar, PANCHRON) for the
    same passage. NFKC + dash-class collapse + whitespace collapse
    neutralises all three so the content hash is identity-stable across
    corpora."""
    normalised = unicodedata.normalize("NFKC", _BOLD_RE.sub(r"\1", text))
    collapsed = _WS_RE.sub(" ", _DASH_RE.sub("-", normalised))
    # PANCHRON often keeps the leading dialogue-dash (``― Мне лично…``)
    # or the opening guillemet (``«Гейзеры…``) in its KWIC snippet while
    # MAIN drops it. Those are typographic markers around the snippet
    # window, not part of the utterance, so a leading/trailing run of
    # punctuation must not block the dedupe.
    return collapsed.strip(" -«»\"'“”„‚‘’")


def content_hash(
    *,
    text: str,
    year: int | None,
    author: str | None,
    title: str | None,
) -> str:
    """Content-stable identity for a corpus attestation.

    Two records that disagree only in the corpus they came from, in the
    span the server bolded, or in incidental whitespace must hash to the
    same value — that is the invariant the retrieval merge relies on."""
    canonical = "␟".join(
        [
            _normalised_text(text),
            str(year or ""),
            str(author or ""),
            str(title or ""),
        ]
    )
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


class Example(BaseModel):
    """One corpus attestation, merged from the MCP server's flat result list."""

    model_config = ConfigDict(extra="allow")

    example_id: str = Field(
        description="Short integer id (as string) assigned within the run after deduplication. Stable for the duration of the run.",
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
        """Render the bibliographic tail of an attestation.

        RNC's ``title`` field already encodes both the author and the
        publication year (e.g. ``«Э. И. Стогов. Записки (1870-1880)»``);
        printing author and year separately on top of that would duplicate
        them. We trust the title when it's present and only add the author
        if the title doesn't already lead with it."""
        title = (self.title or "").strip()
        author = (self.author or "").strip()
        if title:
            if author and not title.startswith(author):
                return f"{author}. {title}"
            return title
        bits = []
        if author:
            bits.append(author)
        year_marker = self.year_raw or (
            str(self.year) if self.year is not None else ""
        )
        if year_marker:
            bits.append(f"({year_marker})")
        return " ".join(bits) if bits else "Без автора"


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
