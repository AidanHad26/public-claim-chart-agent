from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ClaimElement:
    claim_number: str
    element_label: str
    text: str


@dataclass(frozen=True)
class StandardPassage:
    standard: str
    section: str
    title: str
    text: str
    keywords: tuple[str, ...] = ()
    release: str = ""
    page: int = 0
    source_path: str = ""


@dataclass(frozen=True)
class RetrievalHit:
    passage: StandardPassage
    score: float
    keyword_score: float
    semantic_score: float
    matched_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class PatentContextSnippet:
    section: str
    title: str
    location: str
    text: str
    score: float
    matched_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class ElementAnalysis:
    element: ClaimElement
    selected_hit: RetrievalHit | None
    rationale: str
    confidence: str
    needs_review: bool
    alternatives: tuple[RetrievalHit, ...] = field(default_factory=tuple)
    patent_context: tuple[PatentContextSnippet, ...] = field(default_factory=tuple)
    quoted_evidence: str = ""
    matched: bool = True


@dataclass(frozen=True)
class ParsedPatent:
    title: str
    abstract: str
    elements: tuple[ClaimElement, ...]


@dataclass(frozen=True)
class ClaimChart:
    patent: ParsedPatent
    target_standard: str
    analyses: tuple[ElementAnalysis, ...]
