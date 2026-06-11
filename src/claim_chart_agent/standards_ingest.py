from __future__ import annotations

import logging
import re
from pathlib import Path

from .text import normalize_space
from .vector_store import SQLiteVectorStore, StandardChunk


STANDARD_FILE_RE = re.compile(r"(?P<standard>3GPP\s+TS\s+\d+\.\d+)\s+V(?P<release>[\d.]+)", re.IGNORECASE)
TECHNICAL_STANDARD_FILE_RE = re.compile(
    r"Technical\s+Standard\s+1(?P<series>\d{2})\s+(?P<part>\d{3})\s+v(?P<release>\d+(?:[ ._]\d+){1,3})",
    re.IGNORECASE,
)
SECTION_RE = re.compile(r"(?m)^\s*(?P<section>\d{1,2}(?:\.\d+){0,4})\s+(?P<title>[A-Z][^\n]{3,120})\s*$")


def ingest_standards(standards_dir: Path, db_path: Path) -> int:
    chunks = build_chunks(standards_dir)
    if not chunks:
        raise ValueError(f"No standard chunks were extracted from {standards_dir}.")
    store = SQLiteVectorStore(db_path)
    try:
        store.replace_chunks(chunks)
    finally:
        store.close()
    return len(chunks)


def build_chunks(standards_dir: Path) -> list[StandardChunk]:
    if not standards_dir.exists():
        raise FileNotFoundError(f"Standards directory not found: {standards_dir}")
    chunks: list[StandardChunk] = []
    for path in sorted(standards_dir.glob("*.pdf")):
        chunks.extend(_chunks_for_pdf(path))
    for path in sorted(standards_dir.glob("*.txt")):
        chunks.extend(_chunks_for_text(path))
    return chunks


def _chunks_for_pdf(path: Path) -> list[StandardChunk]:
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install requirements first: python3 -m pip install -r requirements.txt") from exc

    reader = PdfReader(str(path))
    standard, release = _standard_metadata(path)
    chunks: list[StandardChunk] = []
    current_section = ""
    current_title = ""
    for page_number, page in enumerate(reader.pages, start=1):
        page_text = page.extract_text() or ""
        page_text = _strip_boilerplate(page_text)
        segments, current_section, current_title = _section_segments(
            page_text,
            current_section=current_section,
            current_title=current_title,
            detect_headings="contents" not in page_text[:500].lower(),
        )
        for segment_section, segment_title, segment_text in segments:
            chunks.extend(
                _chunk_text(
                    text=segment_text,
                    path=path,
                    standard=standard,
                    release=release,
                    section=segment_section,
                    title=segment_title,
                    page=page_number,
                )
            )
    return chunks


def _chunks_for_text(path: Path) -> list[StandardChunk]:
    standard, release = _standard_metadata(path)
    text = path.read_text(encoding="utf-8")
    return _chunk_text(
        text=text,
        path=path,
        standard=standard,
        release=release,
        section="",
        title="",
        page=1,
    )


def _chunk_text(
    *,
    text: str,
    path: Path,
    standard: str,
    release: str,
    section: str,
    title: str,
    page: int,
    max_words: int = 220,
    overlap_words: int = 45,
) -> list[StandardChunk]:
    subchunks: list[StandardChunk] = []
    for sub_title, sub_text in _information_element_subsections(text):
        if sub_text != text:
            subchunks.extend(
                _chunk_text(
                    text=sub_text,
                    path=path,
                    standard=standard,
                    release=release,
                    section=section,
                    title=f"{title} - {sub_title}",
                    page=page,
                    max_words=max_words,
                    overlap_words=overlap_words,
                )
            )
    if subchunks:
        return subchunks

    if not section or section == "unknown":
        return []
    words = normalize_space(text).split()
    chunks: list[StandardChunk] = []
    if len(words) < 25:
        return chunks
    stride = max_words - overlap_words
    for start in range(0, len(words), stride):
        window = words[start : start + max_words]
        if len(window) < 25:
            continue
        chunks.append(
            StandardChunk(
                source_path=str(path),
                standard=standard,
                release=release,
                section=section or "unknown",
                title=title or "Untitled section",
                page=page,
                text=" ".join(window),
            )
        )
    return chunks


def _standard_metadata(path: Path) -> tuple[str, str]:
    match = STANDARD_FILE_RE.search(path.stem)
    if match:
        return normalize_space(match.group("standard").upper()), match.group("release").rstrip(".")
    match = TECHNICAL_STANDARD_FILE_RE.search(path.stem)
    if match:
        standard = f"3GPP TS {match.group('series')}.{match.group('part')}"
        release = ".".join(re.findall(r"\d+", match.group("release")))
        return standard, release
    return path.stem, ""


def _strip_boilerplate(text: str) -> str:
    lines = []
    for line in text.splitlines():
        clean = normalize_space(line)
        if not clean:
            continue
        if clean.lower().startswith("3gpp"):
            continue
        if clean.lower().startswith("etsi"):
            continue
        if "technical specification" in clean.lower():
            continue
        lines.append(clean)
    return "\n".join(lines)


def _is_table_of_contents_heading(title: str) -> bool:
    lowered = title.lower()
    return "..." in title or lowered.startswith("contents") or lowered.startswith("intellectual property")


def _section_segments(
    text: str,
    *,
    current_section: str,
    current_title: str,
    detect_headings: bool,
) -> tuple[list[tuple[str, str, str]], str, str]:
    lines = text.splitlines()
    segments: list[tuple[str, str, str]] = []
    buffer: list[str] = []
    section = current_section
    title = current_title

    for line in lines:
        match = SECTION_RE.match(line) if detect_headings else None
        if match and not _is_table_of_contents_heading(match.group("title")):
            if buffer:
                segments.append((section or "unknown", title or "Untitled section", "\n".join(buffer)))
                buffer = []
            section = match.group("section")
            title = normalize_space(match.group("title"))
        buffer.append(line)

    if buffer:
        segments.append((section or "unknown", title or "Untitled section", "\n".join(buffer)))
    return segments, section, title


def _information_element_subsections(text: str) -> list[tuple[str, str]]:
    matches = list(
        re.finditer(
            r"(?:^|\s)[–-]\s+(?P<title>[A-Z][A-Za-z0-9-]{2,})\s+The IE\s+",
            text,
        )
    )
    if len(matches) < 2:
        return [("full", text)]
    sections: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        chunk = text[match.start() : end].strip()
        if chunk:
            sections.append((match.group("title"), chunk))
    return sections or [("full", text)]
