#!/usr/bin/env python3
"""
Shrink GDELT CSV exports before sending to an LLM: dedupe, sort, compact lines, batch by size.

Typical pipeline:
  python run_gdelt_query.py -o out/raw.csv --max-rows 0
  python prepare_llm_timeline.py -i out/raw.csv -o out/llm_batches

LLM strategy (keeps cost bounded):
  1) Per batch file: "From these lines, output ONLY events that plausibly shifted Hormuz
     strait shipping / energy security risk; one line each; chronological; cite id=..."
  2) Concatenate batch outputs → one short "candidates" list
  3) Final small merge pass: dedupe narratives, order chronologically, drop weak items

No API calls here — preprocessing only.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class Row:
    globalevent_id: str
    sql_date: str
    actor1: str
    actor2: str
    geo: str
    event_code: str
    goldstein: str
    tone: str
    mentions: int
    sources: int
    url: str

    def compact_line(self, include_url: bool, max_url: int) -> str:
        u = self.url.strip()
        if include_url and len(u) > max_url:
            u = u[: max_url - 3] + "..."
        elif not include_url:
            u = ""
        parts = [
            f"id={self.globalevent_id}",
            f"d={self.sql_date}",
            f"a1={_short(self.actor1)}",
            f"a2={_short(self.actor2)}",
            f"geo={_short(self.geo, 80)}",
            f"cameo={self.event_code}",
            f"gs={self.goldstein}",
            f"t={self.tone}",
            f"m={self.mentions}",
            f"src={self.sources}",
        ]
        if include_url:
            parts.append(f"url={u}")
        return "|".join(parts)


def _short(s: str, n: int = 40) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def sql_date_to_date(s: str) -> date | None:
    s = s.strip()
    if len(s) != 8 or not s.isdigit():
        return None
    y, m, d = int(s[:4]), int(s[4:6]), int(s[6:8])
    try:
        return date(y, m, d)
    except ValueError:
        return None


def iso_week_key(d: date) -> tuple[int, int]:
    y, w, _ = d.isocalendar()
    return y, w


def parse_row(r: dict[str, str]) -> Row | None:
    def g(*keys: str) -> str:
        for k in keys:
            if k in r and r[k] is not None and str(r[k]).strip() != "":
                return str(r[k]).strip()
        lower = {a.lower(): b for a, b in r.items()}
        for k in keys:
            lk = k.lower()
            if lk in lower and str(lower[lk]).strip() != "":
                return str(lower[lk]).strip()
        return ""

    gid = g("GlobaleventID", "globaleventid")
    sd = g("SQLDATE", "sqldate")
    if not gid or not sd:
        return None
    try:
        mentions = int(float(g("NumMentions", "nummentions") or "0"))
    except ValueError:
        mentions = 0
    try:
        sources = int(float(g("NumSources", "numsources") or "0"))
    except ValueError:
        sources = 0
    return Row(
        globalevent_id=gid,
        sql_date=sd,
        actor1=g("Actor1Name", "actor1name"),
        actor2=g("Actor2Name", "actor2name"),
        geo=g("ActionGeo_FullName", "actiongeo_fullname"),
        event_code=g("EventCode", "eventcode"),
        goldstein=g("GoldsteinScale", "goldsteinscale"),
        tone=g("AvgTone", "avgtone"),
        mentions=mentions,
        sources=sources,
        url=g("SOURCEURL", "sourceurl"),
    )


def read_rows(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows: list[Row] = []
        for raw in reader:
            pr = parse_row(raw)
            if pr:
                rows.append(pr)
    return rows


def dedupe_best_mentions(rows: list[Row]) -> list[Row]:
    best: dict[str, Row] = {}
    for r in rows:
        cur = best.get(r.globalevent_id)
        if cur is None or r.mentions > cur.mentions:
            best[r.globalevent_id] = r
    return list(best.values())


def per_week_top(rows: list[Row], k: int) -> list[Row]:
    if k <= 0:
        return rows
    buckets: dict[tuple[int, int], list[Row]] = defaultdict(list)
    unassigned: list[Row] = []
    for r in rows:
        d = sql_date_to_date(r.sql_date)
        if d is None:
            unassigned.append(r)
            continue
        buckets[iso_week_key(d)].append(r)
    out: list[Row] = []
    for _wk, bucket in sorted(buckets.items()):
        bucket.sort(key=lambda x: x.mentions, reverse=True)
        out.extend(bucket[:k])
    out.extend(unassigned)
    return out


def sort_chronological(rows: list[Row]) -> list[Row]:
    def key(r: Row) -> tuple[int, int]:
        d = sql_date_to_date(r.sql_date)
        if d is None:
            return (99999999, -r.mentions)
        return (int(r.sql_date), -r.mentions)

    return sorted(rows, key=key)


def rough_tokens(chars: int) -> int:
    return max(1, math.ceil(chars / 4))


def batched_lines(lines: list[str], chars_per_batch: int) -> list[list[str]]:
    batches: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for line in lines:
        add = len(line) + 1
        if cur and size + add > chars_per_batch:
            batches.append(cur)
            cur = []
            size = 0
        cur.append(line)
        size += add
    if cur:
        batches.append(cur)
    return batches


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Prepare compact batched text for LLM timeline curation.")
    p.add_argument("-i", "--input", type=Path, required=True, help="CSV from run_gdelt_query.py -o")
    p.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("out/llm_batches"),
        help="Directory for batch_000.txt, batch_001.txt, ...",
    )
    p.add_argument(
        "--max-rows",
        type=int,
        default=0,
        help="After dedupe / weekly cap, keep only first N rows (0 = no cap).",
    )
    p.add_argument(
        "--per-week-top",
        type=int,
        default=0,
        help="Keep top K rows by NumMentions per ISO week (0 = disable). Strong cost saver.",
    )
    p.add_argument(
        "--chars-per-batch",
        type=int,
        default=14_000,
        help="Target max characters per batch file (roughly chars/4 tokens).",
    )
    p.add_argument(
        "--include-url",
        action="store_true",
        help="Include SOURCEURL (long); default strips url= field entirely.",
    )
    p.add_argument(
        "--max-url-chars",
        type=int,
        default=80,
        help="When --include-url, truncate URLs to this length.",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    rows = read_rows(args.input)
    print(f"# loaded {len(rows)} rows", file=sys.stderr)

    rows = dedupe_best_mentions(rows)
    print(f"# after GlobaleventID dedupe: {len(rows)}", file=sys.stderr)

    rows = per_week_top(rows, args.per_week_top)
    if args.per_week_top > 0:
        print(f"# after per-week top-{args.per_week_top}: {len(rows)}", file=sys.stderr)

    rows = sort_chronological(rows)
    if args.max_rows > 0:
        rows = rows[: args.max_rows]
        print(f"# after --max-rows: {len(rows)}", file=sys.stderr)

    lines = [r.compact_line(include_url=args.include_url, max_url=args.max_url_chars) for r in rows]
    total_chars = sum(len(x) + 1 for x in lines)
    print(f"# compact chars ~{total_chars} (~{rough_tokens(total_chars)} tokens @ chars/4)", file=sys.stderr)

    batches = batched_lines(lines, args.chars_per_batch)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for i, batch in enumerate(batches):
        path = args.output_dir / f"batch_{i:03d}.txt"
        header = (
            f"# batch {i+1}/{len(batches)} | rows={len(batch)} | "
            f"chars~{sum(len(x)+1 for x in batch)}\n"
        )
        path.write_text(header + "\n".join(batch) + "\n", encoding="utf-8")
    print(f"# wrote {len(batches)} files under {args.output_dir}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
