from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .openai_api import OpenAIConfigError
from .standards_ingest import build_chunks, ingest_standards


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest 3GPP standards into the local SQLite vector store.")
    parser.add_argument("--standards-dir", type=Path, default=Path("data/standards"))
    parser.add_argument("--db", type=Path, default=Path("data/claim_chart_vectors.sqlite3"))
    parser.add_argument("--dry-run", action="store_true", help="Extract chunks without calling OpenAI or writing the DB.")
    args = parser.parse_args()

    if args.dry_run:
        chunks = build_chunks(args.standards_dir)
        print(f"Extracted {len(chunks)} chunks from {args.standards_dir}")
        for chunk in chunks[:5]:
            print(f"- {chunk.standard} {chunk.section} {chunk.title} p.{chunk.page}: {chunk.text[:120]}")
        return

    try:
        count = ingest_standards(args.standards_dir, args.db)
    except OpenAIConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(f"Ingested {count} standard chunks into {args.db}")


if __name__ == "__main__":
    main()
