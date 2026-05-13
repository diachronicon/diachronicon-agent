from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.json import JSON
from rich.panel import Panel
from rich.table import Table

from diachronicon_agent.core.config import PipelineConfig
from diachronicon_agent.core.events import PipelineEvent
from diachronicon_agent.core.pipeline import run_pipeline

app = typer.Typer(
    add_completion=False,
    help="Drafts Diachronicon variation entries from the Russian National Corpus.",
)
console = Console()


@app.command()
def analyse(
    construction: str = typer.Argument(..., help="The construction's canonical surface form."),
    formula_hint: Optional[str] = typer.Option(
        None, "--formula-hint", "-f", help="Optional formula hint shown to the model."
    ),
    notes: Optional[str] = typer.Option(
        None, "--notes", "-n", help="Optional free-form notes shown to the model."
    ),
    quiet: bool = typer.Option(
        False, "--quiet", "-q", help="Suppress live event prints; only show the summary."
    ),
) -> None:
    """Run the analysis pipeline for one construction."""
    config = PipelineConfig.load()
    on_event = None if quiet else _console_subscriber()
    result = asyncio.run(
        run_pipeline(construction, formula_hint=formula_hint, notes=notes, config=config, on_event=on_event)
    )

    table = Table(title="Run summary", show_header=False)
    table.add_row("Run directory", str(result.run_dir))
    table.add_row("Queries planned", str(len(result.plan.queries)))
    table.add_row("Examples retrieved", str(len(result.examples)))
    table.add_row("Distinct corpora", ", ".join(sorted(result.stats.by_corpus)))
    earliest = result.stats.year_histogram.earliest_year
    latest = result.stats.year_histogram.latest_year
    if earliest or latest:
        table.add_row("Year span", f"{earliest or '?'} – {latest or '?'}")
    console.print(table)


@app.command()
def trace(run_dir: Path = typer.Argument(..., exists=True, file_okay=False)) -> None:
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
                JSON(json.dumps(event.get("payload") or {}, ensure_ascii=False, indent=2)),
                title=f"{event.get('timestamp', '')} · {event.get('type', '')} · {event.get('step_id', '')}",
                expand=False,
            )
        )


def _console_subscriber():
    def _show(event: PipelineEvent) -> None:
        payload = event.payload or {}
        if event.type in {"step_started", "step_finished"}:
            console.print(f"[bold]{event.type}[/bold] · {event.step_id} · " + _summary(payload))
        elif event.type == "tool_call":
            console.print(
                f"[cyan]tool[/cyan] · {event.step_id} · "
                f"{payload.get('tool')}({payload.get('query_alias')}) "
                f"-> {payload.get('result_doc_count')} docs in "
                f"{payload.get('duration_ms', 0):.0f}ms"
            )
        elif event.type == "prompt_built":
            console.print(f"[magenta]prompt[/magenta] · {event.step_id} · model={payload.get('model')}")
        elif event.type == "error":
            console.print(f"[red]error[/red] · {event.step_id} · {payload.get('message')}")
        elif event.type == "structured_output":
            console.print(f"[green]output[/green] · {event.step_id}")

    return _show


def _summary(payload: dict) -> str:
    bits = []
    for k, v in payload.items():
        if isinstance(v, (str, int, float, bool)) or v is None:
            bits.append(f"{k}={v}")
    return ", ".join(bits)


if __name__ == "__main__":  # pragma: no cover
    app()
