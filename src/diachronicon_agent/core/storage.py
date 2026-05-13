from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel


def slugify(text: str) -> str:
    """Filesystem-safe slug, transliterating Cyrillic to a coarse Latin form.

    The slug is only used for run-directory names — it does not need to round-trip
    back to the original string. We collapse anything that is not ``[a-z0-9-]``
    to a single dash."""
    norm = unicodedata.normalize("NFKD", text)
    ascii_form = norm.encode("ascii", "ignore").decode("ascii")
    if ascii_form.strip():
        slug = ascii_form
    else:
        slug = _transliterate(text)
    slug = slug.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    return slug.strip("-") or "construction"


_CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _transliterate(text: str) -> str:
    return "".join(_CYRILLIC.get(ch.lower(), ch) for ch in text)


class RunDirectory:
    """Owns the per-run directory under ``runs/<slug>/<timestamp>/``.

    Any artefact the pipeline wants to persist — schemas, events, the rendered
    report — flows through this class so the layout stays uniform across runs."""

    def __init__(self, root: Path, construction_slug: str, timestamp: datetime | None = None) -> None:
        timestamp = timestamp or datetime.now(timezone.utc)
        self.timestamp = timestamp
        self.path = root / construction_slug / timestamp.strftime("%Y-%m-%dT%H-%M-%S")
        self.path.mkdir(parents=True, exist_ok=True)

    @property
    def events_path(self) -> Path:
        return self.path / "events.jsonl"

    def save_json(self, name: str, obj: Any) -> Path:
        if not name.endswith(".json"):
            name = f"{name}.json"
        out = self.path / name
        out.write_text(_dumps(obj), encoding="utf-8")
        return out

    def write_text(self, name: str, content: str) -> Path:
        out = self.path / name
        out.write_text(content, encoding="utf-8")
        return out

    def read_json(self, name: str) -> Any:
        if not name.endswith(".json"):
            name = f"{name}.json"
        return json.loads((self.path / name).read_text(encoding="utf-8"))


def _dumps(obj: Any) -> str:
    if isinstance(obj, BaseModel):
        return obj.model_dump_json(indent=2)
    return json.dumps(obj, ensure_ascii=False, indent=2, default=_default)


def _default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serialisable")
