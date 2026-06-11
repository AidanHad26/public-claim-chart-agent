from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .models import ClaimElement, ParsedPatent, PatentContextSnippet
from .text import cosine, normalize_space, token_counter, tokens


SECTION_RE = re.compile(
    r"(?im)^\s*(?P<title>abstract|background(?: of the invention)?|summary(?: of the invention)?|"
    r"brief description(?: of the drawings)?|detailed description(?: of the invention)?|"
    r"description|examples?|claims?|what is claimed)\s*:?\s*$"
)


@dataclass(frozen=True)
class PatentContextChunk:
    section: str
    title: str
    location: str
    text: str


class PatentContextAgent:
    def __init__(self, patent_text: str, patent: ParsedPatent, top_k: int = 3) -> None:
        self.patent = patent
        self.top_k = max(1, top_k)
        self.chunks = tuple(_build_chunks(patent_text, patent))

    def select_for_element(self, element: ClaimElement) -> tuple[PatentContextSnippet, ...]:
        if not self.chunks:
            return ()
        query = _context_query(element, self.patent)
        query_counter = token_counter(query)
        query_terms = set(query_counter)
        scored: list[PatentContextSnippet] = []
        for chunk in self.chunks:
            chunk_counter = token_counter(f"{chunk.section} {chunk.title} {chunk.text}")
            matched_terms = tuple(sorted(query_terms & set(chunk_counter)))
            if not matched_terms:
                continue
            score = cosine(query_counter, chunk_counter)
            score += min(len(matched_terms), 8) * 0.015
            if _is_claim_section(chunk):
                score *= 0.82
            scored.append(
                PatentContextSnippet(
                    section=chunk.section,
                    title=chunk.title,
                    location=chunk.location,
                    text=chunk.text,
                    score=score,
                    matched_terms=matched_terms,
                )
            )
        scored.sort(key=lambda item: item.score, reverse=True)
        return tuple(scored[: self.top_k])


def build_context_map(
    patent_text: str,
    patent: ParsedPatent,
    *,
    top_k: int = 3,
) -> dict[str, tuple[PatentContextSnippet, ...]]:
    agent = PatentContextAgent(patent_text, patent, top_k=top_k)
    return {element.element_label: agent.select_for_element(element) for element in patent.elements}


def _build_chunks(patent_text: str, patent: ParsedPatent) -> list[PatentContextChunk]:
    sections = _section_ranges(patent_text)
    chunks: list[PatentContextChunk] = []
    if sections:
        for section, title, body in sections:
            chunks.extend(_window_section(section=section, title=title, text=body))
    else:
        chunks.extend(_window_section(section="Patent", title=patent.title, text=patent_text))
    if patent.abstract:
        chunks.insert(
            0,
            PatentContextChunk(
                section="Abstract",
                title="Abstract",
                location="Abstract",
                text=patent.abstract,
            ),
        )
    return _dedupe_chunks(chunks)


def _section_ranges(text: str) -> list[tuple[str, str, str]]:
    matches = list(SECTION_RE.finditer(text))
    sections: list[tuple[str, str, str]] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        title = normalize_space(match.group("title")).title()
        body = normalize_space(text[start:end])
        if len(tokens(body)) >= 18:
            sections.append((title, title, body))
    return sections


def _window_section(
    *,
    section: str,
    title: str,
    text: str,
    max_words: int = 170,
    overlap_words: int = 35,
) -> list[PatentContextChunk]:
    words = normalize_space(text).split()
    if len(words) < 18:
        return []
    if len(words) <= max_words:
        return [
            PatentContextChunk(
                section=section,
                title=title,
                location=section,
                text=" ".join(words),
            )
        ]
    chunks: list[PatentContextChunk] = []
    stride = max_words - overlap_words
    for start in range(0, len(words), stride):
        window = words[start : start + max_words]
        if len(window) < 18:
            continue
        chunks.append(
            PatentContextChunk(
                section=section,
                title=title,
                location=f"{section} words {start + 1}-{start + len(window)}",
                text=" ".join(window),
            )
        )
    return chunks


def _dedupe_chunks(chunks: list[PatentContextChunk]) -> list[PatentContextChunk]:
    seen: set[str] = set()
    unique: list[PatentContextChunk] = []
    for chunk in chunks:
        key = normalize_space(chunk.text[:240]).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(chunk)
    return unique


def _context_query(element: ClaimElement, patent: ParsedPatent) -> str:
    claim_terms = " ".join(_technical_terms(element.text))
    return "\n".join([element.text, claim_terms, patent.abstract])


def _technical_terms(text: str) -> tuple[str, ...]:
    counts = Counter(tokens(text))
    return tuple(term for term, _ in counts.most_common(12))


def _is_claim_section(chunk: PatentContextChunk) -> bool:
    return chunk.section.lower() in {"claims", "what is claimed"}
