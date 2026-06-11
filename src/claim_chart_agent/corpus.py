from __future__ import annotations

import json
from pathlib import Path

from .models import StandardPassage


def load_corpus(path: Path, target_standard: str | None = None) -> list[StandardPassage]:
    standard_filters = _standard_filter_terms(target_standard or "")
    passages: list[StandardPassage] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at {path}:{line_number}") from exc
            passage = StandardPassage(
                standard=str(record["standard"]),
                section=str(record["section"]),
                title=str(record.get("title", "")),
                text=str(record["text"]),
                keywords=tuple(record.get("keywords", ())),
                release=str(record.get("release", "")),
                page=int(record.get("page", 0) or 0),
                source_path=str(record.get("source_path", "")),
            )
            if not standard_filters or any(term in passage.standard.lower() for term in standard_filters):
                passages.append(passage)
    if not passages:
        raise ValueError(f"No standard passages matched target standard {target_standard!r}.")
    return passages


def _standard_filter_terms(target_standard: str) -> tuple[str, ...]:
    return tuple(part.strip().lower() for part in target_standard.split(",") if part.strip())
