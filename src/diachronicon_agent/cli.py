from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.json import JSON
from rich.panel import Panel
from rich.table import Table

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import PipelineEvent
from diachronicon_agent.core.pipeline import run_pipeline
from diachronicon_agent.schemas.construction import Construction
from diachronicon_agent.schemas.examples import ExampleList
from diachronicon_agent.steps.step5_consolidation import ConsolidationOutput
from diachronicon_agent.steps.step6_render import render_report

app = typer.Typer(
    add_completion=False,
    help=(
        "Drafts Diachronicon variation entries from the Russian National "
        "Corpus."
    ),
)
console = Console()


@app.command()
def analyse(
    construction: str = typer.Argument(
        ..., help="The construction's canonical surface form."
    ),
    formula_hint: Optional[str] = typer.Option(
        None, "--formula-hint", "-f",
        help="Optional formula hint shown to the model.",
    ),
    notes: Optional[str] = typer.Option(
        None, "--notes", "-n",
        help="Optional free-form notes shown to the model.",
    ),
    quiet: bool = typer.Option(
        False, "--quiet", "-q",
        help="Suppress live event prints; only show the summary.",
    ),
) -> None:
    """Run the analysis pipeline for one construction."""
    config = PipelineConfig.load()
    subscriber = _console_subscriber()
    on_event = None if quiet else subscriber.handle
    result = asyncio.run(
        run_pipeline(
            construction,
            formula_hint=formula_hint,
            notes=notes,
            config=config,
            on_event=on_event,
        )
    )

    console.print()
    _print_run_summary(result)
    if not quiet:
        _print_usage_table(subscriber.usages)


@app.command()
def render(
    run_dir: Path = typer.Argument(..., exists=True, file_okay=False)
) -> None:
    """Re-render ``report.md`` from the saved JSON artefacts of a run.

    Reads ``construction.json``, ``examples.json`` and ``final_stages.json``
    from the run directory, applies the current report template, and
    overwrites ``report.md`` in place. No LLM call."""
    construction = Construction.model_validate_json(
        (run_dir / "construction.json").read_text(encoding="utf-8")
    )
    examples = ExampleList.model_validate_json(
        (run_dir / "examples.json").read_text(encoding="utf-8")
    )
    consolidation = ConsolidationOutput.model_validate_json(
        (run_dir / "final_stages.json").read_text(encoding="utf-8")
    )
    config = PipelineConfig.load()
    report = render_report(
        construction=construction,
        consolidation=consolidation,
        examples=examples,
        templates_dir=config.templates_dir,
    )
    out = run_dir / "report.md"
    out.write_text(report, encoding="utf-8")
    console.print(f"[green]wrote[/green] {out}")


@app.command()
def trace(
    run_dir: Path = typer.Argument(..., exists=True, file_okay=False)
) -> None:
    """Pretty-print the events.jsonl from an existing run directory."""
    events_path = run_dir / "events.jsonl"
    if not events_path.exists():
        raise typer.BadParameter(f"No events.jsonl under {run_dir}")
    for raw in events_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        event = json.loads(raw)
        console.print(
            Panel(
                JSON(
                    json.dumps(
                        event.get("payload") or {},
                        ensure_ascii=False,
                        indent=2,
                    )
                ),
                title=(
                    f"{event.get('timestamp', '')} · "
                    f"{event.get('type', '')} · "
                    f"{event.get('step_id', '')}"
                ),
                expand=False,
            )
        )


class _Subscriber:
    """Pretty-prints pipeline events live and remembers token usage."""

    def __init__(self) -> None:
        self.usages: dict[str, dict[str, Any]] = {}

    def handle(self, event: PipelineEvent) -> None:
        payload = event.payload or {}
        step = event.step_id

        if event.type == "step_started":
            console.rule(
                f"[bold cyan]▶ {step}[/bold cyan]", align="left", style="cyan"
            )
            extras = _format_step_started(step, payload)
            if extras:
                console.print(extras)
        elif event.type == "prompt_built":
            console.print(
                f"  [dim]prompt:[/dim] model={payload.get('model')} "
                f"system={_size_chars(payload.get('system_prompt'))} chars, "
                f"user={_size_chars(payload.get('user_prompt'))} chars"
            )
        elif event.type == "tool_call":
            console.print(
                f"  [cyan]tool[/cyan] "
                f"{payload.get('tool')}({payload.get('query_alias')}) "
                f"corpus={payload.get('corpus')} "
                f"docs={payload.get('result_doc_count')} "
                f"in {payload.get('duration_ms', 0):.0f}ms"
            )
        elif event.type == "structured_output":
            self._render_structured_output(step, payload.get("output") or {})
        elif event.type == "model_finished":
            usage = payload.get("usage") or {}
            self.usages[step] = usage
            console.print(
                "  [yellow]tokens[/yellow] "
                f"in={usage.get('input_tokens', 0)} "
                f"out={usage.get('output_tokens', 0)} "
                f"reasoning={_reasoning_tokens(usage)} "
                f"cache_read={usage.get('cache_read_tokens', 0)} "
                f"cache_write={usage.get('cache_write_tokens', 0)} "
                f"requests={usage.get('requests', 0)}"
            )
        elif event.type == "step_finished":
            console.print(
                f"[bold green]✓ {step}[/bold green]  " + _summary(payload)
            )
        elif event.type == "error":
            console.print(
                f"[red]error[/red] · {step} · {payload.get('message')}"
            )

    def _render_structured_output(
        self, step: str, output: dict[str, Any]
    ) -> None:
        if step == "step1_query_planner":
            qs = output.get("queries") or []
            for q in qs:
                args = q.get("args") or {}
                inner = (
                    args.get("query")
                    if isinstance(args.get("query"), dict)
                    else args
                )
                tokens = inner.get("tokens") if isinstance(inner, dict) else []
                lemmas = " ".join(
                    t.get("lemma") or t.get("wordform") or "?"
                    for t in (tokens or [])
                )
                console.print(
                    f"  [green]query[/green] {q.get('alias')} "
                    f"({q.get('source_probe')}): {lemmas}"
                )
            note = output.get("homonymy_note")
            if note:
                console.print(f"  [green]homonymy:[/green] {note}")
        elif step == "step3_stage_analysis":
            stages = output.get("candidate_stages") or []
            for s in stages:
                subtype = s.get("subtype") or "—"
                console.print(
                    f"  [green]stage[/green] {s.get('order_index')}. "
                    f"{s.get('short_name')} "
                    f"[{s.get('level')}/{s.get('change_type')}/{subtype}]"
                )
            fq = output.get("followup_queries") or []
            for q in fq:
                console.print(
                    f"  [yellow]followup[/yellow] {q.get('alias')}: "
                    f"{q.get('rationale')}"
                )
            crit = output.get("homonymy_criteria")
            if crit:
                console.print(f"  [green]homonymy:[/green] {crit}")
        elif step == "step5_consolidation":
            for s in output.get("final_stages") or []:
                subtype = s.get("subtype") or "—"
                console.print(
                    f"  [green]final[/green] {s.get('order_index')}. "
                    f"{s.get('short_name')} "
                    f"[{s.get('level')}/{s.get('change_type')}/{subtype}]"
                )
            for sc in output.get("special_cases") or []:
                console.print(
                    f"  [yellow]special[/yellow] [{sc.get('kind')}] "
                    f"{sc.get('description', '')[:120]}"
                )


def _console_subscriber() -> _Subscriber:
    return _Subscriber()


def _format_step_started(step: str, payload: dict[str, Any]) -> str:
    if step == "step1_query_planner":
        return f"  Construction: «{payload.get('construction')}»"
    if step == "step2_retrieval":
        return (
            f"  Construction: «{payload.get('construction')}», "
            f"queries={payload.get('query_count')}"
        )
    if step == "step3_stage_analysis":
        return (
            f"  example_count={payload.get('example_count')}, "
            f"followups_enabled={payload.get('followups_enabled')}"
        )
    if step == "step4_targeted_retrieval":
        return (
            f"  followups={payload.get('followup_count')}, "
            f"existing={payload.get('existing_example_count')}"
        )
    if step == "step5_consolidation":
        return (
            f"  candidates={payload.get('candidate_count')}, "
            f"supporting_examples={payload.get('supporting_example_count')}"
        )
    return ""


def _size_chars(value: Any) -> int:
    return len(value) if isinstance(value, str) else 0


def _print_run_summary(result: Any) -> None:
    table = Table(title="Run summary", show_header=False)
    table.add_row("Run directory", str(result.run_dir))
    table.add_row("Queries planned", str(len(result.plan.queries)))
    table.add_row("Examples retrieved", str(len(result.examples)))
    table.add_row(
        "Distinct corpora", ", ".join(sorted(result.stats.by_corpus))
    )
    earliest = result.stats.year_histogram.earliest_year
    latest = result.stats.year_histogram.latest_year
    if earliest or latest:
        table.add_row("Year span", f"{earliest or '?'} – {latest or '?'}")
    if result.stage_analysis is not None:
        table.add_row(
            "Stages drafted",
            str(len(result.stage_analysis.candidate_stages)),
        )
        table.add_row(
            "Followup queries",
            str(len(result.stage_analysis.followup_queries)),
        )
    if result.consolidation is not None:
        table.add_row(
            "Final stages",
            str(len(result.consolidation.final_stages)),
        )
        table.add_row(
            "Special cases",
            str(len(result.consolidation.special_cases)),
        )
    console.print(table)


def _reasoning_tokens(usage: dict[str, Any]) -> int:
    """Return whichever reasoning / thinking count the provider surfaced.

    Anthropic does not split thinking out of `output_tokens`, so this is
    always 0 there; Google reports `thoughts_tokens` and OpenAI-style
    providers (incl. DeepSeek) report `reasoning_tokens`, both inside
    `usage.details`."""
    details = usage.get("details") or {}
    return int(
        details.get("reasoning_tokens")
        or details.get("thoughts_tokens")
        or 0
    )


def _print_usage_table(usages: dict[str, dict[str, Any]]) -> None:
    if not usages:
        return
    table = Table(title="Token usage")
    table.add_column("Step")
    table.add_column("input", justify="right")
    table.add_column("output", justify="right")
    table.add_column("reasoning", justify="right")
    table.add_column("cache read", justify="right")
    table.add_column("cache write", justify="right")
    table.add_column("requests", justify="right")
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "requests": 0,
    }
    for step, u in usages.items():
        reasoning = _reasoning_tokens(u)
        totals["input_tokens"] += int(u.get("input_tokens") or 0)
        totals["output_tokens"] += int(u.get("output_tokens") or 0)
        totals["reasoning_tokens"] += reasoning
        totals["cache_read_tokens"] += int(u.get("cache_read_tokens") or 0)
        totals["cache_write_tokens"] += int(u.get("cache_write_tokens") or 0)
        totals["requests"] += int(u.get("requests") or 0)
        table.add_row(
            step,
            str(u.get("input_tokens", 0)),
            str(u.get("output_tokens", 0)),
            str(reasoning),
            str(u.get("cache_read_tokens", 0)),
            str(u.get("cache_write_tokens", 0)),
            str(u.get("requests", 0)),
        )
    table.add_section()
    table.add_row(
        "[bold]total[/bold]",
        str(totals["input_tokens"]),
        str(totals["output_tokens"]),
        str(totals["reasoning_tokens"]),
        str(totals["cache_read_tokens"]),
        str(totals["cache_write_tokens"]),
        str(totals["requests"]),
    )
    console.print(table)


def _summary(payload: dict) -> str:
    bits = []
    for k, v in payload.items():
        if isinstance(v, (str, int, float, bool)) or v is None:
            bits.append(f"{k}={v}")
    return ", ".join(bits)


if __name__ == "__main__":  # pragma: no cover
    app()
