"""CLI script to index sample_docs into Qdrant."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ingestion.indexer import index_documents


def main() -> None:
    parser = argparse.ArgumentParser(description="Index knowledge base markdown files.")
    parser.add_argument(
        "--chunk-mode",
        choices=["chapter", "subsection"],
        default="subsection",
        help="Heading granularity for Employee Handbook splitting.",
    )
    args = parser.parse_args()
    summary = index_documents(chunk_mode=args.chunk_mode)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
