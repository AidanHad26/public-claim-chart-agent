from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .examples import load_chart_example_notes
from .exporters import chart_to_html, chart_to_markdown, write_docx
from .openai_api import OpenAIConfigError
from .production import generate_production_chart
from .cli import _slug


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate an OpenAI-backed claim chart from the local vector store.")
    parser.add_argument("patent", type=Path)
    parser.add_argument("--db", type=Path, default=Path("data/claim_chart_vectors.sqlite3"))
    parser.add_argument("--standard", default="", help="Optional target standard filter, e.g. '36.331'.")
    parser.add_argument("--examples-dir", type=Path, default=Path("data/example-claim-charts"))
    parser.add_argument("--out-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--top-k", type=int, default=8)
    args = parser.parse_args()

    try:
        chart = generate_production_chart(
            patent_path=args.patent,
            db_path=args.db,
            target_standard=args.standard,
            top_k=args.top_k,
            chart_example_notes=load_chart_example_notes(args.examples_dir),
        )
    except OpenAIConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    args.out_dir.mkdir(parents=True, exist_ok=True)
    base = _slug(chart.patent.title) or args.patent.stem
    markdown_path = args.out_dir / f"{base}_production_claim_chart.md"
    html_path = args.out_dir / f"{base}_production_claim_chart.html"
    docx_path = args.out_dir / f"{base}_production_claim_chart.docx"
    markdown_path.write_text(chart_to_markdown(chart), encoding="utf-8")
    html_path.write_text(chart_to_html(chart), encoding="utf-8")
    write_docx(chart, docx_path)
    print(f"Generated Markdown: {markdown_path}")
    print(f"Generated DOCX: {docx_path}")
    print(f"Generated HTML: {html_path}")


if __name__ == "__main__":
    main()
