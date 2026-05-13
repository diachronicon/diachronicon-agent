from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

EventType = Literal[
    "step_started",
    "prompt_built",
    "tool_call",
    "model_chunk",
    "model_finished",
    "structured_output",
    "step_finished",
    "info",
    "error",
]


class PipelineEvent(BaseModel):
    """Anything observable that happens during a run."""

    model_config = ConfigDict(extra="allow")

    type: EventType
    step_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    payload: dict[str, Any] = Field(default_factory=dict)


Subscriber = Callable[[PipelineEvent], None]


class EventBus:
    """Tiny synchronous pub/sub.

    The bus is intentionally synchronous to keep step code readable. Subscribers
    are expected to be quick (write to a file, push to a queue, render a Rich
    line); blocking ones should hop themselves onto a thread or task."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, fn: Subscriber) -> None:
        self._subscribers.append(fn)

    def emit(self, event: PipelineEvent) -> None:
        for fn in self._subscribers:
            try:
                fn(event)
            except Exception:
                pass


class JsonlRecorder:
    """Subscriber that appends every event verbatim to a JSONL file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, event: PipelineEvent) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")


def emit(
    bus: EventBus,
    event_type: EventType,
    step_id: str,
    **payload: Any,
) -> PipelineEvent:
    event = PipelineEvent(type=event_type, step_id=step_id, payload=_jsonable(payload))
    bus.emit(event)
    return event


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    try:
        json.dumps(obj)
        return obj
    except TypeError:
        return repr(obj)
