from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLAIM_CHARTING_SKILL = ROOT / "skills" / "claim-charting" / "SKILL.md"
LTE_PATTERNS = ROOT / "skills" / "claim-charting" / "references" / "3gpp-lte-patterns.md"


@dataclass(frozen=True)
class RuntimeSkill:
    name: str
    system_guidance: str
    retrieval_guidance: str
    coordinator_guidance: str


def load_claim_charting_skill(include_lte_patterns: bool = True) -> RuntimeSkill:
    body = _read_markdown_body(CLAIM_CHARTING_SKILL)
    patterns = _read_markdown_body(LTE_PATTERNS) if include_lte_patterns else ""
    return RuntimeSkill(
        name="claim-charting",
        system_guidance=_compact(
            f"""
            Claim charting skill guidance:
            {body}

            Example-derived 3GPP/LTE patterns:
            {patterns}
            """
        ),
        retrieval_guidance=_compact(_extract_section(patterns, "Retrieval hints")),
        coordinator_guidance=_compact(
            """
            Coordinator rules:
            - Preserve attorney-style grouping where labels group multiple parsed elements.
            - Treat attorney example charts as positive expected mappings, not confidence labels.
            - Ensure every evidence quote identifies the source standard and section.
            - Keep weak mappings visible with attorney-review flags.
            - Evaluate retrieval by expected section recall before judging LLM analysis.
            """
        ),
    )


def _read_markdown_body(path: Path) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return text.strip()


def _extract_section(text: str, heading_fragment: str) -> str:
    if not text:
        return ""
    lines = text.splitlines()
    selected: list[str] = []
    capturing = False
    for line in lines:
        if line.startswith("## ") and heading_fragment.lower() in line.lower():
            capturing = True
        elif capturing and line.startswith("## "):
            break
        if capturing:
            selected.append(line)
    return "\n".join(selected)


def _compact(text: str, max_chars: int = 12000) -> str:
    lines = [line.rstrip() for line in text.strip().splitlines()]
    compacted = "\n".join(line for line in lines if line.strip())
    return compacted[:max_chars]
