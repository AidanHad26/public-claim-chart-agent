from __future__ import annotations

import argparse
import html
import json
import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .evidence_format import clean_standard_text
from .openai_api import judge_evidence_equivalence
from .text import tokens


STANDARD_RE = re.compile(r"(?:3GPP\s+)?(?:TS\s+)?(?P<standard>\d{2}\.\d{3})", re.IGNORECASE)
SECTION_RE = re.compile(r"(?:section|sec\.?|§)\s*(?P<section>\d{1,2}(?:\.\d+){0,4})", re.IGNORECASE)
STANDALONE_SECTION_RE = re.compile(r"\b(?P<section>\d{1,2}(?:\.\d+){1,4})\b")
STANDARD_SECTION_RE = re.compile(
    r"(?:3GPP\s+)?(?:TS\s+)?(?P<standard>\d{2}\.\d{3})"
    r"(?:\s*,?\s*v?\d+(?:\.\d+){1,3})?"
    r"(?:\s*,?\s*(?:section|sec\.?|§))?\s+"
    r"(?P<section>\d{1,2}(?:\.\d+){0,4})",
    re.IGNORECASE,
)
PAGE_RE = re.compile(r"\b(?:p\.?|page)\s*(?P<page>\d{1,4})\b", re.IGNORECASE)
TABLE_RE = re.compile(r"\bTable\s+(?P<table>\d+(?:\.\d+)*-\d+)\b", re.IGNORECASE)
FIGURE_RE = re.compile(r"\bFigure\s+(?P<figure>\d+(?:\.\d+)*-\d+)\b", re.IGNORECASE)
IE_RE = re.compile(r"\b(?:IE\s+)?(?P<ie>NeighCellConfig|SystemInformationBlockType\d+|MeasObject[A-Za-z0-9]*)\b")
ELEMENT_LABEL_RE = re.compile(r"^\s*(?:(?i:claim)\s*)?(?P<label>\d+(?:\.\d+)?|[A-Z])\s*[:.)-]?\s*")
STANDARD_REF_RE = re.compile(
    r"\[(?P<ref>\d+)\]\s*(?:3GPP\s+)?(?:TS\s+)?(?P<standard>\d{2}\.\d{3})",
    re.IGNORECASE,
)
BRACKET_REF_RE = re.compile(r"\[(?P<ref>\d+)\]")


@dataclass(frozen=True)
class EvidenceIdentifiers:
    standards: frozenset[str] = frozenset()
    sections: frozenset[tuple[str, str]] = frozenset()
    section_numbers: frozenset[str] = frozenset()
    pages: frozenset[int] = frozenset()
    tables: frozenset[str] = frozenset()
    figures: frozenset[str] = frozenset()
    ies: frozenset[str] = frozenset()
    terms: frozenset[str] = frozenset()


@dataclass(frozen=True)
class HumanMapping:
    elements: tuple[str, ...]
    claim_text: str
    evidence_text: str
    identifiers: EvidenceIdentifiers


@dataclass(frozen=True)
class AiMapping:
    element: str
    claim_text: str
    evidence_text: str
    identifiers: EvidenceIdentifiers


@dataclass(frozen=True)
class RowScore:
    elements: tuple[str, ...]
    human_mapping: str
    ai_mapping: str
    score: int
    label: str
    reason: str


@dataclass(frozen=True)
class EvaluationReport:
    label_file: str
    output_file: str
    average_score: float
    counts: dict[str, int]
    rows: tuple[RowScore, ...]
    extras: tuple[AiMapping, ...] = field(default_factory=tuple)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate generated claim chart mappings against attorney labels.")
    human_group = parser.add_mutually_exclusive_group(required=True)
    human_group.add_argument("--labels", type=Path, help="Example label JSON for the human chart.")
    human_group.add_argument("--human-chart", type=Path, help="Attorney-written claim chart DOCX.")
    parser.add_argument("--output", type=Path, required=True, help="Generated AI chart output (.md or .html).")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    parser.add_argument("--use-llm", action="store_true", help="Use OpenAI only for ambiguous technical equivalence rows.")
    args = parser.parse_args()

    if args.human_chart:
        report = evaluate_chart_output(args.human_chart, args.output, use_llm=args.use_llm)
    else:
        report = evaluate_output(args.labels, args.output, use_llm=args.use_llm)
    if args.json:
        print(json.dumps(_report_payload(report), indent=2))
        return
    _print_report(report)


def evaluate_output(label_path: Path, output_path: Path, *, use_llm: bool = False) -> EvaluationReport:
    human_rows = load_human_mappings(label_path)
    ai_rows = load_ai_mappings(output_path)
    return _evaluate_rows(
        human_rows=human_rows,
        ai_rows=ai_rows,
        human_file=str(label_path),
        output_file=str(output_path),
        use_llm=use_llm,
    )


def evaluate_chart_output(human_chart_path: Path, output_path: Path, *, use_llm: bool = False) -> EvaluationReport:
    ai_rows = load_ai_mappings(output_path)
    human_rows = load_human_chart_mappings(human_chart_path, ai_rows=ai_rows)
    return _evaluate_rows(
        human_rows=human_rows,
        ai_rows=ai_rows,
        human_file=str(human_chart_path),
        output_file=str(output_path),
        use_llm=use_llm,
    )


def _evaluate_rows(
    *,
    human_rows: list[HumanMapping],
    ai_rows: list[AiMapping],
    human_file: str,
    output_file: str,
    use_llm: bool,
) -> EvaluationReport:
    ai_by_element = {row.element: row for row in ai_rows if row.element}
    covered_elements = {element for row in human_rows for element in row.elements}
    scores: list[RowScore] = []
    for human_row in human_rows:
        matching_ai = [ai_by_element[element] for element in human_row.elements if element in ai_by_element]
        if not matching_ai:
            scores.append(
                RowScore(
                    elements=human_row.elements,
                    human_mapping=_mapping_summary(human_row.identifiers),
                    ai_mapping="missing",
                    score=0,
                    label="missing",
                    reason="No AI row found for the human claim element mapping.",
                )
            )
            continue
        ai_combined = _combine_ai_mappings(matching_ai)
        row_score = score_mapping(human_row, ai_combined)
        if use_llm and row_score.score < 3:
            row_score = _llm_adjusted_score(human_row, ai_combined, row_score)
        scores.append(row_score)

    extras = tuple(row for row in ai_rows if row.element and row.element not in covered_elements)
    counts: dict[str, int] = {"exact": 0, "equivalent": 0, "partial": 0, "mismatch": 0, "missing": 0, "extra": len(extras)}
    for score in scores:
        counts[score.label] = counts.get(score.label, 0) + 1
    average = sum(score.score for score in scores) / max(len(scores), 1)
    return EvaluationReport(
        label_file=human_file,
        output_file=output_file,
        average_score=average,
        counts=counts,
        rows=tuple(scores),
        extras=extras,
    )


def load_human_mappings(label_path: Path) -> list[HumanMapping]:
    payload = json.loads(label_path.read_text(encoding="utf-8"))
    rows: list[HumanMapping] = []
    for mapping in payload.get("expected_mappings", []):
        sections = mapping.get("sections", [])
        evidence_parts = [str(mapping.get("claim_text") or "")]
        for section in sections:
            evidence_parts.append(
                " ".join(
                    [
                        str(section.get("standard") or ""),
                        str(section.get("section") or ""),
                        str(section.get("title") or ""),
                        str(section.get("excerpt") or section.get("quote") or section.get("text") or ""),
                    ]
                )
            )
        if mapping.get("notes"):
            evidence_parts.append(str(mapping["notes"]))
        evidence_text = clean_standard_text(" ".join(evidence_parts))
        identifiers = extract_identifiers(evidence_text)
        identifiers = _with_label_sections(identifiers, sections)
        rows.append(
            HumanMapping(
                elements=tuple(str(element) for element in mapping.get("elements", ())),
                claim_text=str(mapping.get("claim_text") or ""),
                evidence_text=evidence_text,
                identifiers=identifiers,
            )
        )
    return rows


def load_human_chart_mappings(human_chart_path: Path, *, ai_rows: list[AiMapping] | None = None) -> list[HumanMapping]:
    tables = _docx_tables(human_chart_path)
    standard_refs = _standard_reference_map(tables)
    claim_rows: list[tuple[str, str, EvidenceIdentifiers]] = []
    for table in tables:
        if not table:
            continue
        header = [cell.lower() for cell in table[0]]
        claim_index = _header_index_any(header, ("sample claims", "claim element", "claim"))
        evidence_index = _header_index_any(header, ("excerpts from standard", "standard evidence", "standard"))
        if claim_index is None or evidence_index is None:
            continue
        for row in table[1:]:
            if claim_index >= len(row) or evidence_index >= len(row):
                continue
            claim_text = _clean_cell(row[claim_index])
            evidence_text = _clean_cell(row[evidence_index])
            if not claim_text or not evidence_text or evidence_text.lower().startswith("see claim"):
                continue
            identifiers = _with_reference_sections(
                extract_identifiers(_expand_standard_references(evidence_text, standard_refs)),
                evidence_text,
                standard_refs,
            )
            claim_rows.append((claim_text, evidence_text, identifiers))
        if claim_rows:
            break

    labels = _aligned_human_labels([claim for claim, _, _ in claim_rows], ai_rows or [])
    human_rows: list[HumanMapping] = []
    for index, (claim_text, evidence_text, identifiers) in enumerate(claim_rows):
        label = labels[index] if index < len(labels) else _extract_element_label(claim_text)
        if not label:
            continue
        human_rows.append(
            HumanMapping(
                elements=(label,),
                claim_text=claim_text,
                evidence_text=evidence_text,
                identifiers=identifiers,
            )
        )
    return human_rows


def load_ai_mappings(output_path: Path) -> list[AiMapping]:
    suffix = output_path.suffix.lower()
    if suffix == ".docx":
        rows = _parse_docx_rows(output_path)
        return [row for row in rows if row.element or row.evidence_text]
    text = output_path.read_text(encoding="utf-8", errors="replace")
    if suffix in {".html", ".htm"}:
        rows = _parse_html_rows(text)
    else:
        rows = _parse_markdown_rows(text)
    return [row for row in rows if row.element or row.evidence_text]


def score_mapping(human_row: HumanMapping, ai_row: AiMapping) -> RowScore:
    claim_similarity = _claim_text_similarity(human_row.claim_text, ai_row.claim_text)
    if human_row.claim_text and ai_row.claim_text and claim_similarity < 0.30:
        return _row_score(
            human_row,
            ai_row,
            0,
            "mismatch",
            f"Claim-element text mismatch before evidence comparison (similarity {claim_similarity:.2f}).",
        )
    exact_reason = _exact_match_reason(human_row.identifiers, ai_row.identifiers)
    if exact_reason:
        return _row_score(human_row, ai_row, 3, "exact", exact_reason)
    equivalent_reason = _equivalent_reason(human_row.identifiers, ai_row.identifiers)
    if equivalent_reason:
        return _row_score(human_row, ai_row, 2, "equivalent", equivalent_reason)
    overlap = _term_overlap(human_row.identifiers.terms, ai_row.identifiers.terms)
    if human_row.identifiers.standards & ai_row.identifiers.standards:
        if overlap >= 0.10:
            return _row_score(human_row, ai_row, 1, "partial", f"Same standard with weak text/topic overlap ({overlap:.2f}).")
        return _row_score(human_row, ai_row, 1, "partial", "Same broad standard, but no matching section/table/figure/IE.")
    if overlap >= 0.22:
        return _row_score(human_row, ai_row, 1, "partial", f"Text/topic overlap without matching citation ({overlap:.2f}).")
    return _row_score(human_row, ai_row, 0, "mismatch", "No matching standard evidence identifiers or meaningful excerpt overlap.")


def extract_identifiers(text: str) -> EvidenceIdentifiers:
    cleaned = clean_standard_text(html.unescape(text))
    standards = {_normalize_standard(match.group("standard")) for match in STANDARD_RE.finditer(cleaned)}
    sections = set()
    section_numbers = {match.group("section") for match in SECTION_RE.finditer(cleaned)}
    for match in STANDALONE_SECTION_RE.finditer(cleaned):
        value = match.group("section")
        if value not in standards and _valid_standalone_section_match(cleaned, match):
            section_numbers.add(value)
    for match in STANDARD_SECTION_RE.finditer(cleaned):
        standard = _normalize_standard(match.group("standard"))
        section = match.group("section")
        standards.add(standard)
        section_numbers.add(section)
        sections.add((standard, section))
    if len(standards) == 1 and section_numbers:
        for standard in standards:
            for section in section_numbers:
                sections.add((standard, section))
    pages = {int(match.group("page")) for match in PAGE_RE.finditer(cleaned)}
    tables = {match.group("table").lower() for match in TABLE_RE.finditer(cleaned)}
    figures = {match.group("figure").lower() for match in FIGURE_RE.finditer(cleaned)}
    ies = {_normalize_ie(match.group("ie")) for match in IE_RE.finditer(cleaned)}
    terms = frozenset(tokens(cleaned))
    return EvidenceIdentifiers(
        standards=frozenset(standards),
        sections=frozenset(sections),
        section_numbers=frozenset(section_numbers),
        pages=frozenset(pages),
        tables=frozenset(tables),
        figures=frozenset(figures),
        ies=frozenset(ies),
        terms=terms,
    )


def _with_label_sections(identifiers: EvidenceIdentifiers, sections: list[dict[str, Any]]) -> EvidenceIdentifiers:
    standards: set[str] = set()
    section_numbers: set[str] = set()
    section_pairs: set[tuple[str, str]] = set()
    for section in sections:
        standard = _normalize_standard(str(section.get("standard") or ""))
        section_id = str(section.get("section") or "").strip()
        if not standard or not section_id:
            continue
        standards.add(standard)
        section_numbers.add(section_id)
        section_pairs.add((standard, section_id))
    return EvidenceIdentifiers(
        standards=frozenset(standards),
        sections=frozenset(section_pairs),
        section_numbers=frozenset(section_numbers),
        pages=identifiers.pages,
        tables=identifiers.tables,
        figures=identifiers.figures,
        ies=identifiers.ies,
        terms=identifiers.terms,
    )


def _with_reference_sections(
    identifiers: EvidenceIdentifiers,
    evidence_text: str,
    standard_refs: dict[str, str],
) -> EvidenceIdentifiers:
    if not standard_refs:
        return identifiers
    standards = set(identifiers.standards)
    section_numbers = set(identifiers.section_numbers)
    section_pairs = set(identifiers.sections)
    for ref_match in BRACKET_REF_RE.finditer(evidence_text):
        standard = standard_refs.get(ref_match.group("ref"))
        if not standard:
            continue
        standards.add(standard)
        next_ref = BRACKET_REF_RE.search(evidence_text, ref_match.end())
        segment = evidence_text[ref_match.end() : next_ref.start() if next_ref else len(evidence_text)]
        for section_match in STANDALONE_SECTION_RE.finditer(segment):
            section = section_match.group("section")
            if not _valid_standalone_section_match(segment, section_match):
                continue
            section_numbers.add(section)
            section_pairs.add((standard, section))
    return EvidenceIdentifiers(
        standards=frozenset(standards),
        sections=frozenset(section_pairs),
        section_numbers=frozenset(section_numbers),
        pages=identifiers.pages,
        tables=identifiers.tables,
        figures=identifiers.figures,
        ies=identifiers.ies,
        terms=identifiers.terms,
    )


def _parse_markdown_rows(text: str) -> list[AiMapping]:
    rows: list[AiMapping] = []
    header: list[str] | None = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [_clean_cell(cell) for cell in _split_markdown_row(line)]
        if not cells:
            continue
        if all(set(cell.strip()) <= {"-", ":"} for cell in cells):
            continue
        lowered = [cell.lower() for cell in cells]
        if any("claim element" in cell for cell in lowered) and any("standard evidence" in cell for cell in lowered):
            header = lowered
            continue
        if header is None or not any("standard evidence" in cell for cell in header):
            continue
        claim_index = _header_index(header, "claim element")
        evidence_index = _header_index(header, "standard evidence")
        if claim_index is None or evidence_index is None or claim_index >= len(cells) or evidence_index >= len(cells):
            continue
        rows.append(_ai_mapping_from_cells(cells[claim_index], cells[evidence_index]))
    return rows


def _parse_html_rows(text: str) -> list[AiMapping]:
    parser = _TableParser()
    parser.feed(text)
    rows: list[AiMapping] = []
    for table in parser.tables:
        if not table:
            continue
        header = [cell.lower() for cell in table[0]]
        if not any("claim element" in cell for cell in header) or not any("standard evidence" in cell for cell in header):
            continue
        claim_index = _header_index(header, "claim element")
        evidence_index = _header_index(header, "standard evidence")
        if claim_index is None or evidence_index is None:
            continue
        for row in table[1:]:
            if claim_index < len(row) and evidence_index < len(row):
                rows.append(_ai_mapping_from_cells(row[claim_index], row[evidence_index]))
        break
    return rows


def _parse_docx_rows(path: Path) -> list[AiMapping]:
    raw_rows = next(iter(_docx_tables(path)), [])
    if not raw_rows:
        return []
    header = [cell.lower() for cell in raw_rows[0]]
    if not any("claim element" in cell for cell in header) or not any("standard evidence" in cell for cell in header):
        return []
    claim_index = _header_index(header, "claim element")
    evidence_index = _header_index(header, "standard evidence")
    if claim_index is None or evidence_index is None:
        return []
    rows: list[AiMapping] = []
    for row in raw_rows[1:]:
        if claim_index < len(row) and evidence_index < len(row):
            rows.append(_ai_mapping_from_cells(row[claim_index], row[evidence_index]))
    return rows


def _docx_tables(path: Path) -> list[list[list[str]]]:
    with zipfile.ZipFile(path) as archive:
        try:
            document_xml = archive.read("word/document.xml")
        except KeyError:
            return []
    root = ElementTree.fromstring(document_xml)
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    tables: list[list[list[str]]] = []
    for table in root.findall(".//w:tbl", namespace):
        raw_rows: list[list[str]] = []
        for table_row in table.findall("w:tr", namespace):
            cells: list[str] = []
            for cell in table_row.findall("w:tc", namespace):
                paragraphs: list[str] = []
                for paragraph in cell.findall("w:p", namespace):
                    parts = [node.text or "" for node in paragraph.findall(".//w:t", namespace)]
                    if parts:
                        paragraphs.append("".join(parts))
                cells.append(_clean_cell("\n".join(paragraphs)))
            if cells:
                raw_rows.append(cells)
        if raw_rows:
            tables.append(raw_rows)
    return tables


def _ai_mapping_from_cells(claim_cell: str, evidence_cell: str) -> AiMapping:
    claim_text = _clean_cell(claim_cell)
    evidence_text = _clean_cell(evidence_cell)
    label = _extract_element_label(claim_text)
    return AiMapping(
        element=label,
        claim_text=claim_text,
        evidence_text=evidence_text,
        identifiers=extract_identifiers(evidence_text),
    )


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._table: list[list[str]] = []
        self._row: list[str] = []
        self._cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._in_table = True
            self._table = []
        elif self._in_table and tag == "tr":
            self._in_row = True
            self._row = []
        elif self._in_row and tag in {"td", "th"}:
            self._in_cell = True
            self._cell = []
        elif self._in_cell and tag == "br":
            self._cell.append("\n")
        elif self._in_cell and tag in {"div", "p", "li"}:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._in_cell:
            self._row.append(_clean_cell("".join(self._cell)))
            self._in_cell = False
            self._cell = []
        elif tag == "tr" and self._in_row:
            if self._row:
                self._table.append(self._row)
            self._in_row = False
        elif self._in_cell and tag in {"div", "p", "li"}:
            self._cell.append(" ")
        elif tag == "table" and self._in_table:
            self.tables.append(self._table)
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell.append(data)


def _split_markdown_row(line: str) -> list[str]:
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    cells: list[str] = []
    buffer: list[str] = []
    escaped = False
    for char in value:
        if escaped:
            buffer.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "|":
            cells.append("".join(buffer))
            buffer = []
        else:
            buffer.append(char)
    cells.append("".join(buffer))
    return cells


def _header_index(header: list[str], name: str) -> int | None:
    for index, value in enumerate(header):
        if name in value:
            return index
    return None


def _header_index_any(header: list[str], names: tuple[str, ...]) -> int | None:
    for name in names:
        index = _header_index(header, name)
        if index is not None:
            return index
    return None


def _clean_cell(value: str) -> str:
    text = html.unescape(value)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = text.replace("\\|", "|")
    return clean_standard_text(text)


def _extract_element_label(claim_text: str) -> str:
    match = ELEMENT_LABEL_RE.match(claim_text)
    return match.group("label") if match else ""


def _standard_reference_map(tables: list[list[list[str]]]) -> dict[str, str]:
    refs: dict[str, str] = {}
    for table in tables:
        for row in table[:8]:
            for cell in row:
                for match in STANDARD_REF_RE.finditer(cell):
                    refs[match.group("ref")] = _normalize_standard(match.group("standard"))
        if refs:
            return refs
    return refs


def _expand_standard_references(evidence_text: str, standard_refs: dict[str, str]) -> str:
    expanded = evidence_text
    for ref, standard in standard_refs.items():
        expanded = re.sub(rf"\[{re.escape(ref)}\]", f"3GPP TS {standard}", expanded)
    return expanded


def _aligned_human_labels(human_claims: list[str], ai_rows: list[AiMapping]) -> list[str]:
    ai_labeled = [row for row in ai_rows if row.element]
    if len(human_claims) == len(ai_labeled):
        return [row.element for row in ai_labeled]

    sequence_labels = _claim_sequence_labels(human_claims)
    if sequence_labels:
        return sequence_labels

    labels: list[str] = []
    used: set[str] = set()
    for human_claim in human_claims:
        explicit = _extract_element_label(human_claim)
        if explicit and explicit not in used:
            labels.append(explicit)
            used.add(explicit)
            continue
        candidates = [row for row in ai_labeled if row.element not in used]
        if not candidates:
            labels.append(explicit)
            continue
        best = max(candidates, key=lambda row: _claim_text_similarity(human_claim, row.claim_text))
        labels.append(best.element)
        used.add(best.element)
    return labels


def _claim_sequence_labels(human_claims: list[str]) -> list[str]:
    if not human_claims:
        return []
    first_label = _extract_element_label(human_claims[0])
    if not first_label or "." in first_label:
        return []
    labels = [first_label]
    child_index = 1
    for claim in human_claims[1:]:
        explicit = _extract_element_label(claim)
        if explicit:
            labels.append(explicit)
            if explicit.startswith(first_label + "."):
                try:
                    child_index = max(child_index, int(explicit.split(".", 1)[1]) + 1)
                except ValueError:
                    child_index += 1
            continue
        labels.append(f"{first_label}.{child_index}")
        child_index += 1
    return labels


def _claim_text_similarity(left: str, right: str) -> float:
    left_terms = set(tokens(left))
    right_terms = set(tokens(right))
    if not left_terms or not right_terms:
        return 0.0
    return len(left_terms & right_terms) / len(left_terms | right_terms)


def _valid_standalone_section_match(text: str, match: re.Match[str]) -> bool:
    value = match.group("section")
    try:
        first_number = int(value.split(".", 1)[0])
    except ValueError:
        return False
    if first_number > 20:
        return False
    if match.start() > 0 and text[match.start() - 1] == ".":
        return False
    if match.end() < len(text) and text[match.end()] == ".":
        return False
    return True


def _combine_ai_mappings(rows: list[AiMapping]) -> AiMapping:
    evidence_text = " ".join(row.evidence_text for row in rows)
    claim_text = " ".join(row.claim_text for row in rows)
    element = ",".join(row.element for row in rows if row.element)
    return AiMapping(
        element=element,
        claim_text=claim_text,
        evidence_text=evidence_text,
        identifiers=extract_identifiers(evidence_text),
    )


def _exact_match_reason(human_ids: EvidenceIdentifiers, ai_ids: EvidenceIdentifiers) -> str:
    for human_standard, human_section in human_ids.sections:
        for ai_standard, ai_section in ai_ids.sections:
            if human_standard == ai_standard and ai_section == human_section:
                return f"Same standard section: {human_standard} {ai_section} matches expected {human_section}."
    if human_ids.tables & ai_ids.tables:
        return f"Same table: {', '.join(sorted(human_ids.tables & ai_ids.tables))}."
    if human_ids.figures & ai_ids.figures:
        return f"Same figure: {', '.join(sorted(human_ids.figures & ai_ids.figures))}."
    if human_ids.ies & ai_ids.ies:
        return f"Same information element: {', '.join(sorted(human_ids.ies & ai_ids.ies))}."
    if _term_overlap(human_ids.terms, ai_ids.terms) >= 0.55:
        return "High excerpt/topic overlap."
    return ""


def _equivalent_reason(human_ids: EvidenceIdentifiers, ai_ids: EvidenceIdentifiers) -> str:
    for human_standard, human_section in human_ids.sections:
        for ai_standard, ai_section in ai_ids.sections:
            if human_standard == ai_standard and _section_related(human_section, ai_section):
                return f"Related section in same standard: expected {human_standard} {human_section}, found {ai_section}."
    if human_ids.standards & ai_ids.standards and _term_overlap(human_ids.terms, ai_ids.terms) >= 0.18:
        return "Same standard with moderate technical-term overlap."
    if human_ids.ies and ai_ids.ies and _term_overlap(human_ids.terms, ai_ids.terms) >= 0.12:
        return "Related information-element evidence."
    return ""


def _section_related(left: str, right: str) -> bool:
    return left.startswith(right + ".") or right.startswith(left + ".")


def _term_overlap(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _row_score(human_row: HumanMapping, ai_row: AiMapping, score: int, label: str, reason: str) -> RowScore:
    return RowScore(
        elements=human_row.elements,
        human_mapping=_mapping_summary(human_row.identifiers),
        ai_mapping=_mapping_summary(ai_row.identifiers),
        score=score,
        label=label,
        reason=reason,
    )


def _llm_adjusted_score(human_row: HumanMapping, ai_row: AiMapping, deterministic: RowScore) -> RowScore:
    judgment = judge_evidence_equivalence(
        claim_element=human_row.claim_text,
        human_evidence={
            "identifiers": _identifiers_payload(human_row.identifiers),
            "text": human_row.evidence_text[:2500],
        },
        ai_evidence={
            "identifiers": _identifiers_payload(ai_row.identifiers),
            "text": ai_row.evidence_text[:2500],
        },
    )
    score = int(judgment.get("score", deterministic.score))
    label = str(judgment.get("label", deterministic.label))
    reason = f"LLM equivalence: {judgment.get('reason', '')} Deterministic baseline: {deterministic.reason}"
    return RowScore(
        elements=deterministic.elements,
        human_mapping=deterministic.human_mapping,
        ai_mapping=deterministic.ai_mapping,
        score=score,
        label=label,
        reason=reason,
    )


def _mapping_summary(ids: EvidenceIdentifiers) -> str:
    parts: list[str] = []
    if ids.sections:
        parts.extend(f"{standard} {section}" for standard, section in sorted(ids.sections))
    elif ids.standards:
        parts.extend(sorted(ids.standards))
    if ids.tables:
        parts.extend(f"Table {table}" for table in sorted(ids.tables))
    if ids.figures:
        parts.extend(f"Figure {figure}" for figure in sorted(ids.figures))
    if ids.ies:
        parts.extend(sorted(ids.ies))
    return "; ".join(parts) if parts else "no citation extracted"


def _identifiers_payload(ids: EvidenceIdentifiers) -> dict[str, object]:
    return {
        "standards": sorted(ids.standards),
        "sections": [f"{standard} {section}" for standard, section in sorted(ids.sections)],
        "pages": sorted(ids.pages),
        "tables": sorted(ids.tables),
        "figures": sorted(ids.figures),
        "ies": sorted(ids.ies),
    }


def _normalize_standard(value: str) -> str:
    match = STANDARD_RE.search(value)
    return match.group("standard") if match else value.replace("3GPP TS", "").replace("TS", "").strip()


def _normalize_ie(value: str) -> str:
    return value.strip()


def _report_payload(report: EvaluationReport) -> dict[str, object]:
    return {
        "label_file": report.label_file,
        "output_file": report.output_file,
        "average_score": round(report.average_score, 3),
        "counts": report.counts,
        "rows": [
            {
                "elements": row.elements,
                "human_mapping": row.human_mapping,
                "ai_mapping": row.ai_mapping,
                "score": row.score,
                "label": row.label,
                "reason": row.reason,
            }
            for row in report.rows
        ],
        "extras": [
            {
                "element": row.element,
                "claim_text": row.claim_text,
                "ai_mapping": _mapping_summary(row.identifiers),
            }
            for row in report.extras
        ],
    }


def _print_report(report: EvaluationReport) -> None:
    print(f"Output evaluation: {Path(report.output_file).name}")
    print(f"Labels: {Path(report.label_file).name}")
    print(f"Average mapping score: {report.average_score:.2f}/3")
    print(
        "Counts: "
        + ", ".join(f"{label}={count}" for label, count in report.counts.items() if count)
    )
    for row in report.rows:
        print(f"{row.label.upper()} score={row.score} elements {', '.join(row.elements)}")
        print(f"  human: {row.human_mapping}")
        print(f"  ai:    {row.ai_mapping}")
        print(f"  why:   {row.reason}")
    for extra in report.extras:
        print(f"EXTRA element {extra.element}: {_mapping_summary(extra.identifiers)}")


if __name__ == "__main__":
    main()
