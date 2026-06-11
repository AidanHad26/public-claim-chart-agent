from __future__ import annotations

import re
from dataclasses import dataclass

from .models import ElementAnalysis, RetrievalHit
from .text import normalize_space


SYMBOL_REPLACEMENTS = {
    "\u00a0": " ",
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2022": "-",
    "\u2026": "...",
    "\u00d7": "x",
    "\u2212": "-",
    "\u22c5": "*",
    "\u2208": " in ",
    "\u2260": "!=",
    "\u2261": "=",
    "\u2264": "<=",
    "\u2265": ">=",
    "\u2297": "x",
    "\u0394": "Delta",
    "\u03b2": "beta",
    "\u03c5": "upsilon",
    "\u23a1": "[",
    "\u23a2": "[",
    "\u23a3": "[",
    "\u23a4": "]",
    "\u23a5": "]",
    "\u23a6": "]",
    "\u23a7": "{",
    "\u23a8": "{",
    "\u23a9": "{",
    "\u23aa": "|",
    "\u23ab": "}",
    "\u23ac": "}",
    "\u23ad": "}",
}


@dataclass(frozen=True)
class EvidenceBlock:
    citation: str
    excerpt: str
    has_source: bool


def evidence_block_for_analysis(analysis: ElementAnalysis) -> EvidenceBlock:
    if analysis.selected_hit is None:
        if analysis.quoted_evidence:
            return EvidenceBlock(
                citation="No structured standard citation selected",
                excerpt=clean_standard_text(analysis.quoted_evidence),
                has_source=False,
            )
        return EvidenceBlock(
            citation="No matching standard passage found",
            excerpt="No matching passage found.",
            has_source=False,
        )
    return evidence_block_for_hit(analysis.selected_hit, preferred_text=analysis.quoted_evidence)


def evidence_block_for_hit(hit: RetrievalHit, preferred_text: str = "") -> EvidenceBlock:
    citation = citation_for_hit(hit)
    raw_text = preferred_text.strip() or hit.passage.text
    excerpt = clean_standard_text(raw_text)
    excerpt = _strip_repeated_citation_prefix(excerpt, hit)
    return EvidenceBlock(citation=citation, excerpt=excerpt, has_source=True)


def citation_for_hit(hit: RetrievalHit) -> str:
    passage = hit.passage
    parts = [passage.standard]
    if passage.release:
        parts.append(f"v{passage.release}")
    if passage.section:
        parts.append(f"section {passage.section}")
    if passage.title:
        parts.append(passage.title)
    if passage.page:
        parts.append(f"p. {passage.page}")
    return ", ".join(part for part in parts if part)


def clean_standard_text(text: str) -> str:
    value = text or ""
    for source, replacement in SYMBOL_REPLACEMENTS.items():
        value = value.replace(source, replacement)
    value = value.replace("\r", "\n")
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
    value = re.sub(r"[^\x09\x0a\x0d\x20-\x7e]", "", value)
    value = re.sub(r"\s*\n\s*", "\n", value)
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"\s+([,.;:])", r"\1", value)
    value = re.sub(r"([,;:])(?=[A-Za-z0-9])", r"\1 ", value)
    value = re.sub(r"(?<!\d)\.(?=[A-Za-z])", ". ", value)
    value = re.sub(r"\b([A-Za-z])\s+-\s+([A-Za-z])\b", r"\1-\2", value)
    value = _normalize_bullets(value)
    value = _break_standard_references(value)
    return normalize_space(value)


def _strip_repeated_citation_prefix(text: str, hit: RetrievalHit) -> str:
    section = re.escape(hit.passage.section)
    title = re.escape(hit.passage.title)
    patterns = [
        rf"^{section}\s+{title}\s+",
        rf"^{re.escape(hit.passage.standard)}\s+{section}\s*[:,-]?\s*",
        rf"^section\s+{section}\s*[:,-]?\s*",
    ]
    cleaned = text
    for pattern in patterns:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip() or text


def _normalize_bullets(text: str) -> str:
    value = re.sub(r"\s+-\s+(?=[A-Z][A-Za-z])", "; ", text)
    value = re.sub(r"^\s+-\s+", "", value)
    return value


def _break_standard_references(text: str) -> str:
    value = re.sub(r"\s+(Table\s+\d+(?:\.\d+)*-\d+)", r" \1", text)
    value = re.sub(r"\s+(Figure\s+\d+(?:\.\d+)*-\d+)", r" \1", value)
    return value
