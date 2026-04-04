#!/usr/bin/env python3
"""
Correlate net_signal (from plot_spy_signals --pressure-signal-csv) with Brent (or any ticker)
returns at horizon 0 / +1 / +2 / +3 / +5 / +10 trading days. Small samples → noisy correlations;
use n and p-values cautiously. Regenerate the signal CSV if λ or α changes.

Example (repo root):

  .venv/bin/python3 backtests/abqaiq_khurais_2019/analyze_signal_lead_lag.py \\
    --signal-csv backtests/abqaiq_khurais_2019/out/abqaiq_khurais_events_net_signal.csv \\
    --ticker BZ=F \\
    --start 2019-08-15 --end 2019-10-15

Horizons (after merge on trading date, sorted by date):
  - day_of:    r0_t = ln(close_t / close_{t-1})
  - ahead_kd:  r_k = ln(close_{t+k} / close_t) for k in 1,2,3,5,10
  - Δsignal vs r_{t+k}: Δsignal_t = net_signal_t - net_signal_{t-1}; r_{t+k} = r{k}_fwd_kd
    (e.g. r_{t+1}=r1_fwd_1d, r_{t+2}=r2_fwd_2d, r_{t+3}=r3_fwd_3d).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from price_fetch import fetch_daily_ohlc

# Calendar slack beyond last signal / --end so shift(-10) has forward closes on the price grid.
_FWD_RETURN_BUFFER_DAYS = 40


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Lead/lag: net_signal and Δsignal vs returns (Δs vs r_{t+1}, r_{t+2}, r_{t+3}, …).",
    )
    p.add_argument("--signal-csv", type=Path, required=True, help="CSV with columns date, net_signal")
    p.add_argument("--ticker", type=str, default="BZ=F", help="Yahoo symbol (default Brent front)")
    p.add_argument("--start", type=str, default=None, help="YYYY-MM-DD (optional; else from CSV min − pad)")
    p.add_argument("--end", type=str, default=None, help="YYYY-MM-DD (optional; else from CSV max + pad)")
    p.add_argument("--pad-days", type=int, default=7, help="Extra calendar days for price fetch when dates inferred")
    p.add_argument(
        "--method",
        type=str,
        choices=("pearson", "spearman"),
        default="pearson",
        help="Correlation method",
    )
    p.add_argument(
        "--price-col",
        type=str,
        default=None,
        help="Column from OHLC fetch (default: Adj Close if present else Close)",
    )
    p.add_argument(
        "--also-levels",
        action="store_true",
        help="Also print correlations vs log(close) same day, +1d, +2d, +3d, +5d, +10d (levels, not returns)",
    )
    return p.parse_args()


def pick_price_col(df: pd.DataFrame, override: str | None) -> str:
    if override:
        if override not in df.columns:
            raise SystemExit(f"price column {override!r} not in data: {list(df.columns)}")
        return override
    if "Adj Close" in df.columns:
        return "Adj Close"
    if "Close" in df.columns:
        return "Close"
    raise SystemExit(f"No Adj Close / Close in columns: {list(df.columns)}")


def corr_stats(x: pd.Series, y: pd.Series, method: str) -> tuple[float, float, int]:
    m = x.notna() & y.notna()
    n = int(m.sum())
    if n < 3:
        return float("nan"), float("nan"), n
    a, b = x[m].to_numpy(dtype=float), y[m].to_numpy(dtype=float)
    if method == "pearson":
        r, p = pearsonr(a, b)
    else:
        r, p = spearmanr(a, b)
    return float(r), float(p), n


def main() -> int:
    args = parse_args()
    if not args.signal_csv.is_file():
        print(f"not found: {args.signal_csv}", file=sys.stderr)
        return 1

    sig = pd.read_csv(args.signal_csv)
    if "date" not in sig.columns or "net_signal" not in sig.columns:
        print("CSV must have columns: date, net_signal", file=sys.stderr)
        return 1
    sig["date"] = pd.to_datetime(sig["date"]).dt.normalize()
    sig["net_signal"] = pd.to_numeric(sig["net_signal"], errors="coerce")

    d_min = sig["date"].min().date()
    d_max = sig["date"].max().date()
    if args.start:
        start = date.fromisoformat(args.start)
    else:
        start = d_min - timedelta(days=args.pad_days)
    if args.end:
        end = date.fromisoformat(args.end)
    else:
        end = d_max + timedelta(days=args.pad_days)

    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) + pd.Timedelta(days=1)
    sig_hi = sig["date"].max()
    end_ts = max(end_ts, sig_hi + pd.Timedelta(days=_FWD_RETURN_BUFFER_DAYS))

    df = fetch_daily_ohlc(args.ticker, start_ts, end_ts, auto_adjust=False)
    if df.empty:
        print(f"No price data for {args.ticker}", file=sys.stderr)
        return 1

    col = pick_price_col(df, args.price_col)
    close = df[col].dropna().sort_index()
    close.index = pd.to_datetime(close.index).normalize()

    px = pd.DataFrame({"close": close})
    px["r0_same_day"] = np.log(px["close"] / px["close"].shift(1))
    px["r1_fwd_1d"] = np.log(px["close"].shift(-1) / px["close"])
    px["r2_fwd_2d"] = np.log(px["close"].shift(-2) / px["close"])
    px["r3_fwd_3d"] = np.log(px["close"].shift(-3) / px["close"])
    px["r5_fwd_5d"] = np.log(px["close"].shift(-5) / px["close"])
    px["r10_fwd_10d"] = np.log(px["close"].shift(-10) / px["close"])
    if args.also_levels:
        px["log_close"] = np.log(px["close"])
        px["log_close_fwd1"] = np.log(px["close"].shift(-1))
        px["log_close_fwd2"] = np.log(px["close"].shift(-2))
        px["log_close_fwd3"] = np.log(px["close"].shift(-3))
        px["log_close_fwd5"] = np.log(px["close"].shift(-5))
        px["log_close_fwd10"] = np.log(px["close"].shift(-10))

    px = px.reset_index(names="date")
    px["date"] = pd.to_datetime(px["date"]).dt.normalize()

    merged = sig.merge(px, on="date", how="inner")
    if merged.empty:
        print("No overlapping dates between signal CSV and price bars.", file=sys.stderr)
        return 1

    merged = merged.sort_values("date").reset_index(drop=True)
    merged["delta_signal"] = merged["net_signal"].diff()

    s = merged["net_signal"]
    # (label, y_column, x_series: "net" | "delta")
    rows: list[tuple[str, str, str]] = [
        ("day_of (r0: ln(close/close_prev))", "r0_same_day", "net"),
        ("1d_ahead (r1: ln(close_t+1/close))", "r1_fwd_1d", "net"),
        ("corr(Δsignal_t, r_{t+1})  [Δs=s_t−s_{t−1}]", "r1_fwd_1d", "delta"),
        ("corr(Δsignal_t, r_{t+2})", "r2_fwd_2d", "delta"),
        ("corr(Δsignal_t, r_{t+3})", "r3_fwd_3d", "delta"),
        ("2d_ahead (r2: ln(close_t+2/close))", "r2_fwd_2d", "net"),
        ("3d_ahead (r3: ln(close_t+3/close))", "r3_fwd_3d", "net"),
        ("5d_ahead (r5: ln(close_t+5/close))", "r5_fwd_5d", "net"),
        ("10d_ahead (r10: ln(close_t+10/close))", "r10_fwd_10d", "net"),
    ]

    print(f"# ticker={args.ticker} price_col={col} method={args.method} rows_in_merge={len(merged)}")
    print(f"# signal_csv={args.signal_csv}")
    print()
    hdr = f"{'horizon':<42}  {'n':>5}  {'corr':>10}  {'p_value':>12}"
    print(hdr)
    print("-" * len(hdr))

    for label, c, x_kind in rows:
        x = merged["delta_signal"] if x_kind == "delta" else s
        r, p, n = corr_stats(x, merged[c], args.method)
        pr = f"{r:10.4f}" if np.isfinite(r) else f"{'n/a':>10}"
        pp = f"{p:12.4g}" if np.isfinite(p) else f"{'n/a':>12}"
        print(f"{label:<42}  {n:5d}  {pr}  {pp}")

    if args.also_levels:
        print()
        print("# levels (log close)")
        lvl_rows = [
            ("level day_of log(close)", "log_close"),
            ("level +1d log(close_{t+1})", "log_close_fwd1"),
            ("level +2d log(close_{t+2})", "log_close_fwd2"),
            ("level +3d log(close_{t+3})", "log_close_fwd3"),
            ("level +5d log(close_{t+5})", "log_close_fwd5"),
            ("level +10d log(close_{t+10})", "log_close_fwd10"),
        ]
        for label, c in lvl_rows:
            r, p, n = corr_stats(s, merged[c], args.method)
            pr = f"{r:10.4f}" if np.isfinite(r) else f"{'n/a':>10}"
            pp = f"{p:12.4g}" if np.isfinite(p) else f"{'n/a':>12}"
            print(f"{label:<42}  {n:5d}  {pr}  {pp}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
