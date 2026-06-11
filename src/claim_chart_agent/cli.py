from __future__ import annotations

import argparse
from pathlib import Path

from .agents import ClaimChartPipeline
from .corpus import load_corpus
from .exporters import chart_to_html, chart_to_markdown, write_docx
from .parser import read_patent_text
from .retrieval import HybridRetriever


DEFAULT_CORPUS = Path("data/3gpp_lte_sample.jsonl")
DEFAULT_OUTPUT = Path("outputs")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a patent claim chart against an LTE corpus.")
    parser.add_argument("patent", type=Path, help="Patent text file. PDF works if pypdf is installed.")
    parser.add_argument(
        "--standard",
        default="3GPP TS 36.321",
        help="Target standard name or substring to filter the corpus.",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_CORPUS,
        help="JSONL standard passage corpus.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Directory for generated chart artifacts.",
    )
    parser.add_argument("--top-k", type=int, default=5, help="Passages retrieved per claim element.")
    args = parser.parse_args()

    result = generate_chart(
        patent_path=args.patent,
        corpus_path=args.corpus,
        target_standard=args.standard,
        out_dir=args.out_dir,
        top_k=args.top_k,
    )
    print(f"Generated Markdown: {result['markdown']}")
    print(f"Generated DOCX: {result['docx']}")
    print(f"Generated HTML: {result['html']}")


def generate_chart(
    patent_path: Path,
    corpus_path: Path,
    target_standard: str,
    out_dir: Path,
    top_k: int = 5,
) -> dict[str, Path]:
    patent_text = read_patent_text(patent_path)
    corpus = load_corpus(corpus_path, target_standard=target_standard)
    pipeline = ClaimChartPipeline(
        retriever=HybridRetriever(corpus),
        target_standard=target_standard,
        top_k=top_k,
    )
    chart = pipeline.run(patent_text)

    out_dir.mkdir(parents=True, exist_ok=True)
    base_name = _slug(chart.patent.title) or patent_path.stem
    markdown_path = out_dir / f"{base_name}_claim_chart.md"
    docx_path = out_dir / f"{base_name}_claim_chart.docx"
    html_path = out_dir / f"{base_name}_claim_chart.html"

    markdown_path.write_text(chart_to_markdown(chart), encoding="utf-8")
    html_path.write_text(chart_to_html(chart), encoding="utf-8")
    write_docx(chart, docx_path)
    return {"markdown": markdown_path, "docx": docx_path, "html": html_path}


def _slug(value: str) -> str:
    safe = "".join(character.lower() if character.isalnum() else "-" for character in value)
    return "-".join(part for part in safe.split("-") if part)[:80]


if __name__ == "__main__":
    main()
