#!/usr/bin/env python3
"""Write a deduped GDELT events CSV (same rules as plot_spy_signals --from-gdelt-csv)."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from gdelt_dedupe import dedupe_gdelt_event_rows


def main() -> int:
    p = argparse.ArgumentParser(
        description="Dedupe GDELT CSV: GlobaleventID, then (SQLDATE, AvgTone), then SOURCEURL."
    )
    p.add_argument("-i", "--input", type=Path, required=True, help="Input CSV path")
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output CSV (default: INPUT stem + _deduped.csv next to INPUT)",
    )
    p.add_argument(
        "--no-dedupe",
        action="store_true",
        help="Copy rows only (no dedupe)",
    )
    args = p.parse_args()

    if not args.input.is_file():
        print(f"not found: {args.input}", file=sys.stderr)
        return 1

    out_path = args.output
    if out_path is None:
        out_path = args.input.with_name(f"{args.input.stem}_deduped{args.input.suffix}")

    with args.input.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        if not fieldnames:
            print("CSV has no header", file=sys.stderr)
            return 1
        rows = [dict(r) for r in reader]

    n_in = len(rows)
    if args.no_dedupe:
        out_rows = rows
    else:
        out_rows = dedupe_gdelt_event_rows(rows)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in out_rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})

    print(f"# rows in: {n_in} → out: {len(out_rows)} → {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
