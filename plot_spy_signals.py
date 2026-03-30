#!/usr/bin/env python3
"""
Overlay post-processed “triggered” events on daily SPY prices.

Trading-day alignment
---------------------
GDELT / news dates are calendar days. If an event falls on a weekend or NYSE
holiday, the marker is placed on the **last trading day on or before** the event
date (previous session close), so the point sits on a real SPY bar.

Input: JSONL (one JSON object per line). Fields:
  - event_date: \"YYYY-MM-DD\" or \"YYYYMMDD\" (required)
  - sentiment: number in [-1, 1] or \"bearish\" / \"neutral\" / \"bullish\" (required)
  - source_event_id, summary, label: optional (shown in console if alignment skips)

Example:
  export MPLCONFIGDIR="$(pwd)/.mplconfig" && mkdir -p "$MPLCONFIGDIR"   # if ~/.matplotlib is not writable
  python plot_spy_signals.py --signals data/signals.example.jsonl -o out/spy_overlay.png
"""

from __future__ import annotations

import argparse
import bisect
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
import yfinance as yf


@dataclass
class Signal:
    event_date: date
    sentiment_raw: object
    extras: dict


def parse_event_date(s: str) -> date:
    s = s.strip()
    if len(s) == 8 and s.isdigit():
        y, m, d = int(s[:4]), int(s[4:6]), int(s[6:8])
        return date(y, m, d)
    return date.fromisoformat(s)


def load_signals_jsonl(path: Path) -> list[Signal]:
    out: list[Signal] = []
    with path.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                raise SystemExit(f"{path}:{lineno}: invalid JSON: {e}") from e
            if "event_date" not in obj:
                raise SystemExit(f"{path}:{lineno}: missing event_date")
            if "sentiment" not in obj:
                raise SystemExit(f"{path}:{lineno}: missing sentiment")
            ed = parse_event_date(str(obj["event_date"]))
            sent = obj["sentiment"]
            extras = {k: v for k, v in obj.items() if k not in ("event_date", "sentiment")}
            out.append(Signal(event_date=ed, sentiment_raw=sent, extras=extras))
    return out


def ts_to_naive_date(ts: pd.Timestamp) -> date:
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("America/New_York")
    return ts.date()


def sentiment_style(raw: object) -> tuple[float, tuple[float, float, float] | str, str]:
    """
    Returns (numeric_score, matplotlib_color, short_label).
    Numeric sentiment maps on [-1, 1] to an RGB tuple; strings use fixed hex colors.
    """
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        v = max(-1.0, min(1.0, float(raw)))
        if v < -0.33:
            label = f"bearish ({v:.2f})"
        elif v > 0.33:
            label = f"bullish ({v:.2f})"
        else:
            label = f"neutral ({v:.2f})"
        # RdYlGn: red low, green high
        t = (v + 1.0) / 2.0
        r = 1.0 - t
        g = t
        b = 0.2 * (1.0 - abs(v))
        return v, (r, g, b), label

    s = str(raw).strip().lower()
    mapping = {
        "bearish": (-1.0, "#d62728", "bearish"),
        "negative": (-1.0, "#d62728", "bearish"),
        "neutral": (0.0, "#7f7f7f", "neutral"),
        "bullish": (1.0, "#2ca02c", "bullish"),
        "positive": (1.0, "#2ca02c", "bullish"),
    }
    if s in mapping:
        return mapping[s][0], mapping[s][1], mapping[s][2]
    return 0.0, "#9467bd", f"other ({raw})"


def last_trading_on_or_before(
    sorted_trade_dates: list[date], event_d: date
) -> date | None:
    pos = bisect.bisect_right(sorted_trade_dates, event_d) - 1
    if pos < 0:
        return None
    return sorted_trade_dates[pos]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Plot SPY with triggered-event markers (JSONL signals).")
    p.add_argument("--signals", type=Path, required=True, help="Path to signals .jsonl")
    p.add_argument("-o", "--out", type=Path, default=None, help="Save figure to this path (PNG). Else display.")
    p.add_argument("--ticker", type=str, default="SPY", help="Yahoo Finance symbol (default SPY)")
    p.add_argument("--start", type=str, default=None, help="Start date YYYY-MM-DD (optional)")
    p.add_argument("--end", type=str, default=None, help="End date YYYY-MM-DD (optional)")
    p.add_argument("--pad-days", type=int, default=7, help="Padding before/after signal range when inferring dates")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    signals = load_signals_jsonl(args.signals)
    if not signals:
        print("No signals loaded.", file=sys.stderr)
        return 1

    event_dates = [s.event_date for s in signals]
    d_min, d_max = min(event_dates), max(event_dates)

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

    df = yf.download(
        args.ticker,
        start=start_ts.isoformat()[:10],
        end=end_ts.isoformat()[:10],
        interval="1d",
        progress=False,
        auto_adjust=False,
    )
    if df.empty:
        print(f"No price data for {args.ticker} in range {start}..{end}", file=sys.stderr)
        return 1

    if isinstance(df.columns, pd.MultiIndex):
        df = df.droplevel(1, axis=1) if df.columns.nlevels > 1 else df

    price_col = "Adj Close" if "Adj Close" in df.columns else "Close"
    closes = df[price_col].dropna()
    closes.index = pd.to_datetime(closes.index)
    trade_dates = sorted({ts_to_naive_date(i) for i in closes.index})
    close_by_trade_date = {
        ts_to_naive_date(i): float(closes.loc[i]) for i in closes.index
    }

    xs: list[pd.Timestamp] = []
    ys: list[float] = []
    colors: list[tuple | str] = []
    edgecolors: list[str] = []
    for sig in signals:
        td = last_trading_on_or_before(trade_dates, sig.event_date)
        if td is None:
            print(f"skip: event {sig.event_date} before first SPY bar ({extras_summary(sig)})", file=sys.stderr)
            continue
        price = close_by_trade_date.get(td)
        if price is None:
            print(f"skip: no close for aligned {td} ({extras_summary(sig)})", file=sys.stderr)
            continue
        _, color, _ = sentiment_style(sig.sentiment_raw)
        xs.append(pd.Timestamp(td))
        ys.append(price)
        colors.append(color)
        edgecolors.append("black")

    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(closes.index, closes.values, color="black", linewidth=1.0, label=f"{args.ticker} {price_col}")

    if xs:
        ax.scatter(
            xs,
            ys,
            c=colors,
            s=80,
            zorder=5,
            edgecolors=edgecolors,
            linewidths=0.8,
            label="triggered events",
        )

    ax.set_title(f"{args.ticker} daily with triggered events (aligned: prior trading day if non-session)")
    ax.set_ylabel(price_col)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    fig.autofmt_xdate()
    ax.grid(True, alpha=0.25)
    ax.legend(loc="upper left")

    fig.tight_layout()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(args.out, dpi=150)
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        plt.show()
    plt.close(fig)
    return 0


def extras_summary(sig: Signal) -> str:
    parts = []
    if "source_event_id" in sig.extras:
        parts.append(f"id={sig.extras['source_event_id']}")
    if "summary" in sig.extras:
        parts.append(str(sig.extras["summary"])[:60])
    return " ".join(parts) if parts else "(no id/summary)"


if __name__ == "__main__":
    raise SystemExit(main())
