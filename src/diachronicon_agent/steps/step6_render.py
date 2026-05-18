from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.examples import Example, ExampleList
from diachronicon_agent.schemas.stages import FinalStage, SpecialCase
from diachronicon_agent.steps.step5_consolidation import ConsolidationOutput

STEP_ID = "step6_render"

_TABLE_SHORT_TEXT_LIMIT = 110

_KIND_LABELS = {
    "wordplay": "Языковая игра",
    "negation": "Отрицание",
    "below_threshold": "Окказиональное изменение",
    "occasional": "Окказиональное употребление",
    "other": "Прочее",
}

_WS_RE = re.compile(r"\s+")


def _cell(value: Any) -> str:
    if value is None:
        return ""
    text = _WS_RE.sub(" ", str(value)).strip()
    return text.replace("|", r"\|")


def _short(text: str, limit: int = _TABLE_SHORT_TEXT_LIMIT) -> str:
    flat = _WS_RE.sub(" ", text).strip()
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def _flat(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _example_long(ex: Example | None) -> str:
    if ex is None:
        return "—"
    year = ex.year if ex.year is not None else "?"
    return f"{year}, {_flat(ex.text)} [{ex.citation}]"


def _example_short(ex: Example | None) -> str:
    if ex is None:
        return "—"
    year = ex.year if ex.year is not None else "?"
    return _cell(f"{year}, {_short(_flat(ex.text))}")


def _kind_label(kind: str) -> str:
    return _KIND_LABELS.get(kind, kind)


def _cap1(value: Any) -> str:
    """Uppercase the first character of a string, leave the rest alone.

    Used for headers — ``short_name`` and the special-case ``kind`` label
    should read as sentence-initial regardless of how the model casually
    wrote them."""
    s = "" if value is None else str(value)
    return (s[0].upper() + s[1:]) if s else s


def _low1(value: Any) -> str:
    """Lowercase the first character of a string. Used for the Russian
    content fields placed after ``:`` (relation, description, attestation
    comment, notes) so the colon is followed by a continuation of the
    preceding noun phrase rather than a new capitalised sentence. English
    typology tags and formulas are not passed through this filter."""
    s = "" if value is None else str(value)
    return (s[0].lower() + s[1:]) if s else s


def render_report(
    *,
    construction: Construction,
    consolidation: ConsolidationOutput,
    examples: ExampleList,
    templates_dir: Path,
) -> str:
    """Render the Russian Markdown report from the consolidated stage list.

    Pure Python — no LLM call. The function looks up the first/last and
    special-case example ids against ``examples`` so the report stays in
    sync with whichever stage ids the consolidation pass settled on."""

    by_id = examples.by_id()

    def _ex(eid: str) -> Example | None:
        return by_id.get(eid)

    def first_long(stage: FinalStage) -> str:
        return _example_long(_ex(stage.first_example_id))

    def last_long(stage: FinalStage) -> str:
        return _example_long(_ex(stage.last_example_id))

    def first_short(stage: FinalStage) -> str:
        return _example_short(_ex(stage.first_example_id))

    def last_short(stage: FinalStage) -> str:
        return _example_short(_ex(stage.last_example_id))

    def example_long(eid: str) -> str:
        return _example_long(_ex(eid))

    env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        undefined=StrictUndefined,
        autoescape=False,
        trim_blocks=False,
        lstrip_blocks=False,
        keep_trailing_newline=True,
    )
    template = env.get_template("report.md")

    final_stages: list[FinalStage] = consolidation.final_stages
    special_cases: list[SpecialCase] = consolidation.special_cases

    return template.render(
        construction=construction,
        final_stages=final_stages,
        special_cases=special_cases,
        homonymy_criteria=consolidation.homonymy_criteria,
        reasoning_summary=consolidation.reasoning_summary,
        first_long=first_long,
        last_long=last_long,
        first_short=first_short,
        last_short=last_short,
        example_long=example_long,
        kind_label=_kind_label,
        cell=_cell,
        cap1=_cap1,
        low1=_low1,
    )
