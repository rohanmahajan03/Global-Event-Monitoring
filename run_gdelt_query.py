#!/usr/bin/env python3
"""
Run SQL against the GDELT Events table in BigQuery (`gdelt-bq.gdeltv2.events`).

One-time setup (local machine, not the Cloud Console):
  pip install -r requirements.txt
  gcloud auth application-default login
  gcloud config set project YOUR_PROJECT_ID

Link this repo to your project (pick one):
  - Copy .env.example to .env and set GOOGLE_CLOUD_PROJECT=...
  - Or: export GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
  - Or: pass --project YOUR_PROJECT_ID

Run:
  python run_gdelt_query.py -o out/events.csv --max-rows 0

Fixed historical window (when SQL uses @start_sql_date / @end_sql_date):
  python run_gdelt_query.py --sql backtests/covid_2020_2023/queries/covid_events.sql \\
    --start-date 2020-03-01 --end-date 2020-04-30 -o backtests/covid_2020_2023/data/trial.csv --max-rows 10000

BigQuery bills bytes scanned on your project; keep filters tight.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from google.cloud import bigquery


def yyyymmdd(d: date) -> int:
    return int(d.strftime("%Y%m%d"))


def load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def resolve_project(explicit: str | None) -> str | None:
    return explicit or os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCLOUD_PROJECT")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Execute a GDELT Events SQL file via BigQuery.")
    p.add_argument(
        "--sql",
        type=Path,
        default=Path(__file__).resolve().parent / "queries" / "example_last_90d.sql",
        help="Path to a .sql file (default: queries/example_last_90d.sql).",
    )
    p.add_argument(
        "--project",
        default=None,
        help="GCP project that runs the job (default: GOOGLE_CLOUD_PROJECT or gcloud default).",
    )
    p.add_argument(
        "--days",
        type=int,
        default=90,
        help="When the SQL uses @start_sql_date / @end_sql_date and --start-date/--end-date are omitted, "
        "window length ending today.",
    )
    p.add_argument(
        "--start-date",
        type=str,
        default=None,
        help="ISO date YYYY-MM-DD. With --end-date, sets @start_sql_date when the SQL uses named params (overrides --days).",
    )
    p.add_argument(
        "--end-date",
        type=str,
        default=None,
        help="ISO date YYYY-MM-DD. With --start-date, sets @end_sql_date when the SQL uses named params (overrides --days).",
    )
    p.add_argument(
        "--max-rows",
        type=int,
        default=100,
        help="Cap rows downloaded (0 = no cap; matches full query result up to SQL LIMIT).",
    )
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write results as CSV here (recommended for pandas/Excel). Omit to print CSV to stdout.",
    )
    return p.parse_args()


def load_sql(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"SQL file not found: {path}")
    return path.read_text(encoding="utf-8")


def main() -> int:
    root = Path(__file__).resolve().parent
    load_env_file(root / ".env")

    args = parse_args()
    sql = load_sql(args.sql)

    job_config = bigquery.QueryJobConfig()
    if "@start_sql_date" in sql or "@end_sql_date" in sql:
        if (args.start_date is None) ^ (args.end_date is None):
            print("error: pass both --start-date and --end-date, or neither.", file=sys.stderr)
            return 2
        if args.start_date is not None and args.end_date is not None:
            try:
                start = date.fromisoformat(args.start_date)
                end = date.fromisoformat(args.end_date)
            except ValueError as e:
                print(f"error: invalid --start-date/--end-date (use YYYY-MM-DD): {e}", file=sys.stderr)
                return 2
            if start > end:
                print("error: --start-date must be on or before --end-date.", file=sys.stderr)
                return 2
        else:
            end = date.today()
            start = end - timedelta(days=max(args.days, 1))

        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("start_sql_date", "INT64", yyyymmdd(start)),
                bigquery.ScalarQueryParameter("end_sql_date", "INT64", yyyymmdd(end)),
            ]
        )
        if args.start_date is not None:
            print(f"# SQL date window: {start} .. {end} (from --start-date / --end-date)", file=sys.stderr)
        else:
            print(f"# SQL date window: {start} .. {end} ({args.days}d ending today)", file=sys.stderr)

    project = resolve_project(args.project)
    client = bigquery.Client(project=project) if project else bigquery.Client()
    job = client.query(sql, job_config=job_config)

    max_results = None if args.max_rows == 0 else args.max_rows
    rows = list(job.result(max_results=max_results))

    print(f"# project: {client.project}", file=sys.stderr)
    if job.total_bytes_processed is not None:
        print(f"# bytes processed: {job.total_bytes_processed}", file=sys.stderr)

    if not rows:
        print("0 rows.", file=sys.stderr)
        return 0

    fieldnames = list(rows[0].keys())
    out_rows = (_row_as_dict(r, fieldnames) for r in rows)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            w.writeheader()
            for d in out_rows:
                w.writerow(d)
        print(f"# wrote {len(rows)} rows -> {args.output}", file=sys.stderr)
    else:
        w = csv.DictWriter(sys.stdout, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for d in out_rows:
            w.writerow(d)

    return 0


def _row_as_dict(row: bigquery.table.Row, fieldnames: list[str]) -> dict[str, object]:
    return {k: row[k] for k in fieldnames}


if __name__ == "__main__":
    raise SystemExit(main())
