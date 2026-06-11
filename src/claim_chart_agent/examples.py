from __future__ import annotations

import logging
from pathlib import Path

from .text import normalize_space


def load_chart_example_notes(path: Path, max_chars: int = 3500) -> str:
    if not path.exists():
        return ""
    parts: list[str] = []
    for pdf in sorted(path.glob("*.pdf")):
        extracted = _read_pdf_text(pdf)
        if extracted:
            parts.append(f"Example chart {pdf.name}: {extracted[:max_chars]}")
    for text_file in sorted(path.glob("*.txt")):
        text = text_file.read_text(encoding="utf-8")
        if text.strip():
            parts.append(f"Example chart {text_file.name}: {normalize_space(text)[:max_chars]}")
    return "\n\n".join(parts)[:max_chars]


def _read_pdf_text(path: Path) -> str:
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return ""
    reader = PdfReader(str(path))
    text = "\n".join(page.extract_text() or "" for page in reader.pages[:3])
    return normalize_space(text)
