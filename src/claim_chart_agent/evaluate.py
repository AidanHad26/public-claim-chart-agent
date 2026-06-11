from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from .parser import parse_patent
from .skills import load_claim_charting_skill
from .vector_store import SQLiteVectorStore


@dataclass(frozen=True)
class MappingResult:
    label_file: str
    elements: tuple[str, ...]
    expected: tuple[str, ...]
    found: tuple[str, ...]
    hit_at_k: bool
    best_rank: int | None


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate retrieval against attorney-selected claim chart labels.")
    parser.add_argument("--labels-dir", type=Path, default=Path("data/example-labels"))
    parser.add_argument("--db", type=Path, default=Path("data/claim_chart_vectors.sqlite3"))
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    args = parser.parse_args()

    results = evaluate_labels(args.labels_dir, args.db, top_k=args.top_k)
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "label_file": result.label_file,
                        "elements": result.elements,
                        "expected": result.expected,
                        "found": result.found,
                        "hit_at_k": result.hit_at_k,
                        "best_rank": result.best_rank,
                    }
                    for result in results
                ],
                indent=2,
            )
        )
        return

    total = len(results)
    hits = sum(1 for result in results if result.hit_at_k)
    print(f"Retrieval section recall@{args.top_k}: {hits}/{total} ({hits / max(total, 1):.1%})")
    for result in results:
        status = "PASS" if result.hit_at_k else "MISS"
        rank = f"rank {result.best_rank}" if result.best_rank is not None else "not found"
        print(f"{status} {result.label_file} elements {', '.join(result.elements)}: {rank}")
        print(f"  expected: {', '.join(result.expected)}")
        print(f"  found:    {', '.join(result.found[:8])}")


def evaluate_labels(labels_dir: Path, db_path: Path, top_k: int = 10) -> list[MappingResult]:
    store = SQLiteVectorStore(db_path)
    skill = load_claim_charting_skill()
    try:
        if store.count() == 0:
            raise RuntimeError(f"No chunks in {db_path}. Run ingestion first.")
        results: list[MappingResult] = []
        for label_path in sorted(labels_dir.glob("claim-chart-*.json")):
            label = json.loads(label_path.read_text(encoding="utf-8"))
            patent = parse_patent(Path(label["patent"]).read_text(encoding="utf-8"))
            element_text_by_id = {element.element_label: element.text for element in patent.elements}
            for mapping in label["expected_mappings"]:
                query = _mapping_query(mapping, element_text_by_id, skill.retrieval_guidance)
                hits = store.search(query, top_k=top_k)
                expected = tuple(_section_key(section["standard"], section["section"]) for section in mapping["sections"])
                found = tuple(_section_key(hit.passage.standard, hit.passage.section) for hit in hits)
                best_rank = _best_rank(expected, found)
                results.append(
                    MappingResult(
                        label_file=label_path.name,
                        elements=tuple(mapping["elements"]),
                        expected=expected,
                        found=found,
                        hit_at_k=best_rank is not None,
                        best_rank=best_rank,
                    )
                )
        return results
    finally:
        store.close()


def _mapping_query(mapping: dict[str, object], element_text_by_id: dict[str, str], retrieval_guidance: str) -> str:
    claim_text = str(mapping.get("claim_text") or "")
    element_texts = [element_text_by_id.get(element_id, "") for element_id in mapping.get("elements", [])]
    return "\n".join([claim_text, *element_texts, retrieval_guidance])


def _best_rank(expected: tuple[str, ...], found: tuple[str, ...]) -> int | None:
    for index, section in enumerate(found, start=1):
        if any(_section_matches(section, target) for target in expected):
            return index
    return None


def _section_matches(found: str, expected: str) -> bool:
    found_standard, found_section = found.split(" ", 1)
    expected_standard, expected_section = expected.split(" ", 1)
    if found_standard != expected_standard:
        return False
    return found_section == expected_section or found_section.startswith(expected_section + ".")


def _section_key(standard: str, section: str) -> str:
    compact_standard = standard.replace("3GPP TS ", "").strip()
    return f"{compact_standard} {section}".strip()


if __name__ == "__main__":
    main()
