#!/usr/bin/env python3
"""
Grid backtest: rolling report-window vs threshold (same signal logic as plot_spy_signals --trade-signals).

For each (window, threshold), walks chronological event days (after same-day sentiment merge).
Signal: BUY if day_avg > roll + threshold; SELL if day_avg < roll - threshold; else neutral.

Position rules (BUY/SELL from rolling±threshold signals):
  - BUY: if short, cover and open long $1000; if flat, open long $1000; if long, hold.
  - SELL: if long, sell and open short $1000; if flat, open short $1000; if short, hold.
  Use ``--strict-invert-only`` to match literal invert-only (no new entries from flat;
  many configs then never trade).

P&L: fractional shares, $1000 notional per new leg. **Default:** fills at the **next session's
open** after the signal day; the price download is extended past ``--end`` so late signals still
have a following bar. Final exit is **last close** in the downloaded range. Use
``--exec-on-close`` to fill on the signal day's close instead (old behavior).

Example:
  python backtest_gdelt_sentiment.py \\
    --from-gdelt-csv backtests/covid_2020_2023/data/covid_events_trial_deduped.csv \\
    --start 2020-03-01 --end 2022-12-31
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from plot_spy_signals import (
    first_trading_on_or_after,
    load_signals_gdelt_csv,
    sentiment_numeric_score,
    ts_to_naive_date,
)
from price_fetch import fetch_daily_ohlc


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


@dataclass
class DayBar:
    d: date
    price: float  # signal-day close (reference / alignment)
    day_avg: float
    roll_by_w: dict[int, float]
    exec_price: float | None  # fill price: next open or same-day close


def rolling_means(scores: list[float], window: int) -> list[float]:
    out: list[float] = []
    for i in range(len(scores)):
        lo = max(0, i - window + 1)
        chunk = scores[lo : i + 1]
        out.append(sum(chunk) / len(chunk))
    return out


def apply_buy(
    side: int,
    shares: float,
    entry: float,
    price: float,
    strict_invert: bool,
) -> tuple[int, float, float, float]:
    """Target long $1000 notional. Returns (new_side, new_shares, new_entry, realized_delta)."""
    realized = 0.0
    if side == 1:
        return side, shares, entry, 0.0
    if strict_invert:
        if side != -1 or shares <= 0:
            return side, shares, entry, 0.0
        realized += shares * (entry - price)
        shares = 1000.0 / price
        return 1, shares, price, realized
    if side == -1 and shares > 0:
        realized += shares * (entry - price)
        shares = 0.0
        side = 0
    if side == 0:
        shares = 1000.0 / price
        side = 1
        entry = price
    return side, shares, entry, realized


def apply_sell_short(
    side: int,
    shares: float,
    entry: float,
    price: float,
    strict_invert: bool,
) -> tuple[int, float, float, float]:
    """Target short $1000 notional."""
    realized = 0.0
    if side == -1:
        return side, shares, entry, 0.0
    if strict_invert:
        if side != 1 or shares <= 0:
            return side, shares, entry, 0.0
        realized += shares * (price - entry)
        shares = 1000.0 / price
        return -1, shares, price, realized
    if side == 1 and shares > 0:
        realized += shares * (price - entry)
        shares = 0.0
        side = 0
    if side == 0:
        shares = 1000.0 / price
        side = -1
        entry = price
    return side, shares, entry, realized


def close_position(side: int, shares: float, entry: float, price: float) -> tuple[int, float, float, float]:
    """Flatten at price; return realized from closing leg."""
    if side == 0 or shares <= 0:
        return 0, 0.0, 0.0, 0.0
    if side == 1:
        return 0, 0.0, 0.0, shares * (price - entry)
    return 0, 0.0, 0.0, shares * (entry - price)


def simulate(
    days: list[DayBar],
    window: int,
    threshold: float,
    strict_invert: bool,
    final_exit_price: float,
) -> tuple[float, int, int, int]:
    """
    Returns (total_pnl, n_buys, n_sells, n_neutral) including final MTM at final_exit_price.
    """
    side, shares, entry = 0, 0.0, 0.0
    realized = 0.0
    n_buy_sig = n_sell_sig = n_neutral = 0

    for bar in days:
        roll = bar.roll_by_w.get(window)
        if roll is None:
            continue
        da = bar.day_avg
        sig = 0
        if da > roll + threshold:
            sig = 1
            n_buy_sig += 1
        elif da < roll - threshold:
            sig = -1
            n_sell_sig += 1
        else:
            n_neutral += 1

        px = bar.exec_price
        if px is None or px <= 0:
            continue

        if sig == 1:
            side, shares, entry, r = apply_buy(side, shares, entry, px, strict_invert)
            realized += r
        elif sig == -1:
            side, shares, entry, r = apply_sell_short(side, shares, entry, px, strict_invert)
            realized += r

    if days:
        _, _, _, r = close_position(side, shares, entry, final_exit_price)
        realized += r

    return realized, n_buy_sig, n_sell_sig, n_neutral


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Grid backtest GDELT sentiment vs rolling mean + threshold.")
    p.add_argument("--from-gdelt-csv", type=Path, required=True)
    p.add_argument("--no-dedupe", action="store_true")
    p.add_argument("--ticker", type=str, default="SPY")
    p.add_argument("--start", type=str, default=None)
    p.add_argument("--end", type=str, default=None)
    p.add_argument("--pad-days", type=int, default=7)
    p.add_argument(
        "--windows",
        type=int,
        nargs="*",
        default=[10, 20, 30, 40, 50],
        help="Rolling report windows (default: 10 20 30 40 50)",
    )
    p.add_argument(
        "--thresholds",
        type=float,
        nargs="*",
        default=[0.05, 0.1, 0.15, 0.2, 0.25],
        help="Thresholds vs rolling mean (default: 0.05 0.1 0.15 0.2 0.25)",
    )
    p.add_argument("-o", "--out-csv", type=Path, default=None, help="Write result table to CSV")
    p.add_argument(
        "--strict-invert-only",
        action="store_true",
        help="BUY only flips short→long; SELL only flips long→short; flat never opens (often zero trades).",
    )
    p.add_argument(
        "--exec-on-close",
        action="store_true",
        help="Fill on the signal day's close. Default: next session's open.",
    )
    return p.parse_args()


def main() -> int:
    root = Path(__file__).resolve().parent
    load_env_file(root / ".env")

    args = parse_args()
    signals = load_signals_gdelt_csv(args.from_gdelt_csv, dedupe=not args.no_dedupe)
    if not signals:
        print("No signals loaded.", file=sys.stderr)
        return 1

    d_min = min(s.event_date for s in signals)
    d_max = max(s.event_date for s in signals)
    start = date.fromisoformat(args.start) if args.start else d_min - timedelta(days=args.pad_days)
    end = date.fromisoformat(args.end) if args.end else d_max + timedelta(days=args.pad_days)

    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) + pd.Timedelta(days=1)
    # Extra calendar days so the last signal date still has a following session for next-open fills.
    if not args.exec_on_close:
        end_ts = end_ts + pd.Timedelta(days=21)

    df = fetch_daily_ohlc(args.ticker, start_ts, end_ts, auto_adjust=False)
    if df.empty:
        print(f"No price data for {args.ticker}", file=sys.stderr)
        return 1
    price_col = "Adj Close" if "Adj Close" in df.columns else "Close"
    open_col = "Open" if "Open" in df.columns else price_col
    closes = df[price_col].dropna()
    closes.index = pd.to_datetime(closes.index)
    trade_dates = sorted({ts_to_naive_date(i) for i in closes.index})
    close_by_td = {ts_to_naive_date(i): float(closes.loc[i]) for i in closes.index}
    open_by_td: dict[date, float] = {}
    for i in closes.index:
        d = ts_to_naive_date(i)
        o = df[open_col].loc[i]
        if pd.notna(o):
            open_by_td[d] = float(o)

    next_open_by_day: dict[date, float | None] = {}
    for i, d in enumerate(trade_dates):
        if i + 1 < len(trade_dates):
            nd = trade_dates[i + 1]
            next_open_by_day[d] = open_by_td.get(nd)
        else:
            next_open_by_day[d] = None

    by_day: dict[date, list[float]] = defaultdict(list)
    price_by_td: dict[date, float] = {}
    reports_chrono: list[tuple[date, date, float]] = []
    for sig in signals:
        td = first_trading_on_or_after(trade_dates, sig.event_date)
        if td is None:
            continue
        pr = close_by_td.get(td)
        if pr is None:
            continue
        sc = sentiment_numeric_score(sig.sentiment_raw)
        by_day[td].append(sc)
        price_by_td[td] = pr
        reports_chrono.append((td, sig.event_date, sc))
    reports_chrono.sort(key=lambda r: (r[0], r[1]))

    if not reports_chrono:
        print("No aligned reports in price window.", file=sys.stderr)
        return 1

    report_idx_last_on_day: dict[date, int] = {}
    for i, (td_aln, _, _) in enumerate(reports_chrono):
        report_idx_last_on_day[td_aln] = i

    scores_ord = [r[2] for r in reports_chrono]
    roll_cache: dict[int, list[float]] = {w: rolling_means(scores_ord, w) for w in args.windows}

    days: list[DayBar] = []
    for td in sorted(by_day.keys()):
        av = sum(by_day[td]) / len(by_day[td])
        pr = price_by_td[td]
        idx = report_idx_last_on_day[td]
        roll_by_w = {w: roll_cache[w][idx] for w in args.windows}
        if args.exec_on_close:
            exec_p = pr
        else:
            exec_p = next_open_by_day.get(td)
        days.append(DayBar(d=td, price=pr, day_avg=av, roll_by_w=roll_by_w, exec_price=exec_p))

    final_exit_price = close_by_td[trade_dates[-1]]

    fill_mode = "signal-day close" if args.exec_on_close else "next-session open"
    print(f"# fills: {fill_mode}; exit MTM: last close ({trade_dates[-1]})", file=sys.stderr)

    results: list[tuple[float, int, int, int, int, float]] = []
    for w in args.windows:
        for t in args.thresholds:
            pnl, nb, ns, nn = simulate(
                days, w, t, args.strict_invert_only, final_exit_price
            )
            results.append((pnl, w, t, nb, ns, nn))

    results.sort(key=lambda x: x[0], reverse=True)

    hdr = f"{'PnL_$':>12}  {'window':>6}  {'thr':>5}  {'buy_sig':>7}  {'sell_sig':>8}  {'neutral':>7}"
    print(hdr)
    print("-" * len(hdr))
    for pnl, w, t, nb, ns, nn in results:
        print(f"{pnl:12.2f}  {w:6d}  {t:5.2f}  {nb:7d}  {ns:8d}  {nn:7d}")

    if args.out_csv:
        args.out_csv.parent.mkdir(parents=True, exist_ok=True)
        with args.out_csv.open("w", encoding="utf-8", newline="") as f:
            f.write("pnl_usd,window,threshold,n_buy_signals,n_sell_signals,n_neutral_days\n")
            for pnl, w, t, nb, ns, nn in results:
                f.write(f"{pnl:.4f},{w},{t},{nb},{ns},{nn}\n")
        print(f"# wrote {args.out_csv}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
