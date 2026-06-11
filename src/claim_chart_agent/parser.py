from __future__ import annotations

import re
from pathlib import Path

from .models import ClaimElement, ParsedPatent
from .text import normalize_space


CLAIM_START_RE = re.compile(r"(?m)^\s*(\d+)\.\s+")
LINE_LABEL_RE = re.compile(r"(?m)^\s*(?P<label>\d+(?:\.\d+)*)\s*:\s*")
INLINE_LABEL_RE = re.compile(r"(?<![\w.])(?P<label>\d+(?:\.\d+)*)\s*:\s*")
ABSTRACT_RE = re.compile(
    r"(?is)\babstract\b\s*(?:\n|:)?\s*(.*?)(?=\n\s*(?:claims?|what is claimed|background|summary)\b|$)"
)
TITLE_RE = re.compile(r"(?im)^\s*(?:title|patent)\s*:?\s*(.+)$")


def read_patent_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        return _read_pdf_text(path)
    return path.read_text(encoding="utf-8")


def _read_pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "PDF parsing requires pypdf. For this MVP, either install pypdf or use a .txt export."
        ) from exc

    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def parse_patent(text: str) -> ParsedPatent:
    title = _extract_title(text)
    abstract = _extract_abstract(text)
    elements = tuple(_extract_claim_elements(text))
    if not elements:
        raise ValueError(
            "No numbered claims were found. Include a Claims section with lines like '1. A method ...'."
        )
    return ParsedPatent(title=title, abstract=abstract, elements=elements)


def _extract_title(text: str) -> str:
    match = TITLE_RE.search(text[:2500])
    if match:
        return normalize_space(match.group(1))
    first_non_empty = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return normalize_space(first_non_empty[:120]) or "Untitled Patent"


def _extract_abstract(text: str) -> str:
    match = ABSTRACT_RE.search(text)
    if match:
        return normalize_space(match.group(1))[:2000]
    return ""


def _extract_claim_elements(text: str) -> list[ClaimElement]:
    claims_region = _claims_region(text)
    labeled_elements = _extract_labeled_claim_elements(claims_region)
    if labeled_elements:
        return labeled_elements

    starts = list(CLAIM_START_RE.finditer(claims_region))
    elements: list[ClaimElement] = []
    if not starts:
        return _extract_standalone_claim_elements(claims_region)

    for index, match in enumerate(starts):
        claim_number = match.group(1)
        body_start = match.end()
        body_end = starts[index + 1].start() if index + 1 < len(starts) else len(claims_region)
        body = normalize_space(claims_region[body_start:body_end])
        if not body:
            continue
        for element_index, element_text in enumerate(_split_claim_body(body), start=1):
            label = f"{claim_number}.{element_index}"
            elements.append(
                ClaimElement(
                    claim_number=claim_number,
                    element_label=label,
                    text=element_text,
                )
            )

    return elements


def _claims_region(text: str) -> str:
    match = re.search(r"(?is)\b(?:claims?|what is claimed)\b\s*:?\s*(.*)$", text)
    return match.group(1) if match else text


def _extract_labeled_claim_elements(text: str) -> list[ClaimElement]:
    matches = list(LINE_LABEL_RE.finditer(text))
    if not _is_claim_label_sequence([match.group("label") for match in matches]):
        matches = list(INLINE_LABEL_RE.finditer(text))
    if not _is_claim_label_sequence([match.group("label") for match in matches]):
        return []

    elements: list[ClaimElement] = []
    for index, match in enumerate(matches):
        label = match.group("label")
        body_start = match.end()
        body_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = _clean_element(text[body_start:body_end])
        if not body:
            continue
        elements.append(
            ClaimElement(
                claim_number=label.split(".", 1)[0],
                element_label=label,
                text=body,
            )
        )
    return elements


def _is_claim_label_sequence(labels: list[str]) -> bool:
    labels = [label for label in labels if label]
    if len(labels) < 2:
        return False
    roots = [label.split(".", 1)[0] for label in labels]
    try:
        root_numbers = [int(root) for root in roots]
    except ValueError:
        return False
    if not root_numbers or root_numbers[0] > 20 or max(root_numbers) > 20:
        return False
    if any("." in label for label in labels):
        return len(set(roots)) <= 2
    return True


def _split_claim_body(body: str) -> list[str]:
    chunks = re.split(
        r"\s*;\s*|\n+|\s+(?=wherein\b)|\s+(?=comprising\b)",
        body,
        flags=re.IGNORECASE,
    )
    cleaned = [_clean_element(chunk) for chunk in chunks]
    cleaned = [chunk for chunk in cleaned if chunk]
    return cleaned or [body]


def _clean_element(value: str) -> str:
    value = normalize_space(value.strip(" .:"))
    value = re.sub(r"(?i)^(and|or)\s+", "", value)
    value = re.sub(r"(?i)^comprising:?\s+", "", value)
    value = re.sub(r"(?i)^wherein\s+", "wherein ", value)
    value = re.sub(r"(?i)\s*;?\s+and$", "", value)
    value = value.rstrip(" ;")
    return value


def _extract_standalone_claim_elements(text: str) -> list[ClaimElement]:
    lines = [normalize_space(line.strip(" ;")) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return []

    elements: list[ClaimElement] = []
    for index, line in enumerate(lines, start=1):
        cleaned = _clean_element(line)
        if not cleaned:
            continue
        elements.append(
            ClaimElement(
                claim_number="1",
                element_label=f"1.{index}",
                text=cleaned,
            )
        )
    if len(elements) == 1:
        return [
            ClaimElement(claim_number="1", element_label=f"1.{index}", text=element)
            for index, element in enumerate(_split_claim_body(elements[0].text), start=1)
        ]
    return elements
