#!/usr/bin/env python3
"""
Overlay post-processed “triggered” events on daily prices (SPY, Brent, etc.).

Each marker is labeled with its sentiment (numeric as +0.08-style; strings truncated).
The x-axis shows one tick per distinct **aligned** event date (not Matplotlib’s auto picks).

Trading-day alignment
---------------------
GDELT / news dates are calendar days. If an event falls on a weekend or NYSE
holiday, the marker is placed on the **first trading day on or after** the event
date (next session), so the point sits on a real SPY bar. Several events that
align to the same trading day are shown as **one** marker with **average**
sentiment (label adds ``(n)`` when ``n > 1``).

Input A — JSONL (one JSON object per line). Fields:
  - event_date: \"YYYY-MM-DD\" or \"YYYYMMDD\" (required)
  - sentiment: number in [-1, 1] or \"bearish\" / \"neutral\" / \"bullish\" (required)
  - source_event_id, summary, label: optional (shown in console if alignment skips)

Input B — GDELT CSV (e.g. from run_gdelt_query.py -o out/geo_only_events.csv):
  - Use --from-gdelt-csv PATH. Dedupe: (1) GlobaleventID → highest NumMentions;
    (2) same SQLDATE + same AvgTone (6 dp) → one row, highest NumMentions;
    (3) same SOURCEURL (normalized) → one row, highest NumMentions (rows with no URL skip (3)).
  - Marker color from AvgTone by default, or from GoldsteinScale with ``--use-goldstein-scale``
    (dedupe still uses AvgTone; GDELT scales ~±10 mapped into [-1, 1] for the palette).
  - ``--pressure-metric`` (GDELT only): plot **net_signal** on a second y-axis. Per trading day ``t``,
    ``risk_addition = Σ(|GS| × mentions × decay)`` over rows with **negative** Goldstein only;
    ``risk_resolution = Σ(GS × mentions × decay)`` over **positive** Goldstein only;
    ``decay = exp(-λ·age)`` with ``age`` = calendar days from SQLDATE to ``t``.
    ``net_signal = risk_addition − α × risk_resolution`` (``α`` = ``--pressure-net-alpha``, default 1).
    Mutually exclusive with ``--use-goldstein-scale``; rolling / trade overlays are ignored.
    Use ``--pressure-signal-csv PATH`` to save the same ``date,net_signal`` series as CSV (with ``-o`` to also save the figure; CSV-only if ``-o`` omitted).

Rolling sentiment (optional)
----------------------------
Use ``--rolling-sentiment-window N`` to draw a second y-axis with the trailing mean of
sentiment over the last ``N`` **individual reports** (after each report is aligned to a
trading day, sorted by that day then event date). At each plotted day (markers are still
same-day averages), the line shows that rolling mean **after the last report** mapped to
that day. Disabled when ``N`` is 0 (default).

Trade hints (optional)
----------------------
* ``--trade-signals``: compare **same-day average** sentiment to the **N-report** rolling
  mean (``N`` = ``--rolling-sentiment-window``, or 10 if that is 0). **BUY** (^) if day avg
  exceeds roll + threshold; **SELL** (v) if day avg is below roll minus threshold
  (``--trade-signal-threshold``, default 0.25).
* ``--trade-signals-last5-mean`` (mutually exclusive with ``--trade-signals``): **BUY** (^)
  if the trailing mean of the **last 5 reports** (same chronology as the rolling line) is
  **> 0**; **SELL** (v) **otherwise** (including ≤ 0). One signal per plotted day.

Examples:
  export MPLCONFIGDIR="$(pwd)/.mplconfig" && mkdir -p "$MPLCONFIGDIR"   # if ~/.matplotlib is not writable
  python plot_spy_signals.py --signals data/signals.example.jsonl -o out/spy_overlay.png
  python plot_spy_signals.py --from-gdelt-csv out/geo_only_events.csv -o out/spy_overlay_gdelt.png
  python plot_spy_signals.py --from-gdelt-csv out/geo_only_events.csv --ticker BZ=F -o out/brent_overlay_gdelt.png
  python plot_spy_signals.py --from-gdelt-csv path/to/events_deduped.csv --start 2020-03-01 --end 2020-04-30 \\
    --rolling-sentiment-window 10 --trade-signals -o out/covid_spy.png
  python plot_spy_signals.py ... --rolling-sentiment-window 5 --trade-signals-last5-mean -o out/covid_last5.png
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from price_fetch import fetch_daily_ohlc

from gdelt_dedupe import dedupe_gdelt_event_rows, row_get as _row_get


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


def avgtone_to_sentiment(avgtone_str: str) -> float:
    """Map GDELT AvgTone (~±10) into [-1, 1] for shared color scale."""
    try:
        x = float(avgtone_str)
    except (TypeError, ValueError):
        return 0.0
    return max(-1.0, min(1.0, x / 10.0))


def goldstein_to_sentiment(gs_str: str) -> float:
    """Map GDELT GoldsteinScale (~±10 conflict/cooperation) into [-1, 1] for shared color scale."""
    try:
        x = float(gs_str)
    except (TypeError, ValueError):
        return 0.0
    return max(-1.0, min(1.0, x / 10.0))


def _parse_num_mentions(s: str) -> int:
    try:
        return max(0, int(float(s)))
    except (TypeError, ValueError):
        return 0


def _parse_goldstein(s: str) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def load_signals_gdelt_csv(path: Path, dedupe: bool, *, use_goldstein_scale: bool = False) -> list[Signal]:
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    if not rows:
        return []

    if dedupe:
        rows = dedupe_gdelt_event_rows(rows)

    out: list[Signal] = []
    for r in rows:
        sd = _row_get(r, "SQLDATE", "sqldate")
        if not sd:
            continue
        ed = parse_event_date(sd)
        if use_goldstein_scale:
            score_s = _row_get(r, "GoldsteinScale", "goldsteinscale") or "0"
            raw_score = goldstein_to_sentiment(score_s)
        else:
            score_s = _row_get(r, "AvgTone", "avgtone") or "0"
            raw_score = avgtone_to_sentiment(score_s)
        gid = _row_get(r, "GlobaleventID", "globaleventid")
        geo = _row_get(r, "ActionGeo_FullName", "actiongeo_fullname")
        gs_s = _row_get(r, "GoldsteinScale", "goldsteinscale") or "0"
        nm_s = _row_get(r, "NumMentions", "nummentions") or "0"
        extras: dict = {
            "source_event_id": gid,
            "summary": geo[:120] if geo else "",
            "GlobaleventID": gid,
            "_goldstein": _parse_goldstein(gs_s),
            "_num_mentions": _parse_num_mentions(nm_s),
        }
        out.append(
            Signal(
                event_date=ed,
                sentiment_raw=raw_score,
                extras=extras,
            )
        )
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


def sentiment_numeric_score(raw: object) -> float:
    """Score in [-1, 1] matching sentiment_style; used to average mixed inputs."""
    return sentiment_style(raw)[0]


def sentiment_annotation_label(raw: object) -> str:
    """Short label above each marker (numeric → scaled score; strings unchanged)."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return f"{float(raw):+.2f}"
    s = str(raw).strip()
    return s[:24] + ("…" if len(s) > 24 else "")


def net_risk_signal_at_t(
    t: date,
    events: list[tuple[date, float, float]],
    lam: float,
    alpha: float,
) -> float:
    """
    risk_addition = Σ(|gs| × nm × decay) for gs < 0
    risk_resolution = Σ(gs × nm × decay) for gs > 0
    net_signal = risk_addition − alpha × risk_resolution
    """
    risk_addition = 0.0
    risk_resolution = 0.0
    for ev_d, gs, nm in events:
        if ev_d > t:
            continue
        age = (t - ev_d).days
        w = nm * math.exp(-lam * age)
        if gs < 0:
            risk_addition += abs(gs) * w
        elif gs > 0:
            risk_resolution += gs * w
    return risk_addition - alpha * risk_resolution


def write_pressure_signal_csv(
    path: Path,
    signal_line_x: list[pd.Timestamp],
    signal_line_y: list[float],
) -> None:
    """One row per trading session in the price series: date, net_signal (same as blue line)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "net_signal"])
        for ts, y in zip(signal_line_x, signal_line_y, strict=True):
            w.writerow([ts_to_naive_date(ts).isoformat(), f"{y:.12g}"])


def first_trading_on_or_after(
    sorted_trade_dates: list[date], event_d: date
) -> date | None:
    pos = bisect.bisect_left(sorted_trade_dates, event_d)
    if pos >= len(sorted_trade_dates):
        return None
    return sorted_trade_dates[pos]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Plot SPY with triggered-event markers (JSONL or GDELT CSV).")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--signals", type=Path, help="Path to signals .jsonl")
    src.add_argument(
        "--from-gdelt-csv",
        type=Path,
        help="GDELT CSV: dedupe GlobaleventID, (SQLDATE, AvgTone), then SOURCEURL; marker color from AvgTone or Goldstein",
    )
    scale_grp = p.add_mutually_exclusive_group()
    scale_grp.add_argument(
        "--use-goldstein-scale",
        action="store_true",
        help="With --from-gdelt-csv: color/label markers from GoldsteinScale (dedupe still uses AvgTone).",
    )
    scale_grp.add_argument(
        "--pressure-metric",
        action="store_true",
        help="With --from-gdelt-csv: plot net_signal = risk_addition − α×risk_resolution (see module doc). "
        "Incompatible with --use-goldstein-scale; disables rolling/trade overlays.",
    )
    p.add_argument(
        "--pressure-decay-lambda",
        type=float,
        default=0.1,
        help="With --pressure-metric: λ (per calendar day) in exp(-λ·age). Default 0.1.",
    )
    p.add_argument(
        "--pressure-net-alpha",
        type=float,
        default=1.0,
        help="With --pressure-metric: α in net = risk_addition − α×risk_resolution. Default 1.0.",
    )
    p.add_argument(
        "--pressure-signal-csv",
        type=Path,
        default=None,
        help="With --pressure-metric: write date,net_signal (same series as the chart) to this CSV. "
        "If set without -o/--out, skip drawing the figure (CSV only).",
    )
    p.add_argument(
        "--no-dedupe",
        action="store_true",
        help="With --from-gdelt-csv, keep all rows (default: GlobaleventID, SQLDATE+AvgTone, SOURCEURL).",
    )
    p.add_argument("-o", "--out", type=Path, default=None, help="Save figure to this path (PNG). Else display.")
    p.add_argument(
        "--ticker",
        type=str,
        default="SPY",
        help="Yahoo Finance symbol (default SPY; Brent front future often BZ=F)",
    )
    p.add_argument("--start", type=str, default=None, help="Start date YYYY-MM-DD (optional)")
    p.add_argument("--end", type=str, default=None, help="End date YYYY-MM-DD (optional)")
    p.add_argument("--pad-days", type=int, default=7, help="Padding before/after signal range when inferring dates")
    p.add_argument(
        "--rolling-sentiment-window",
        type=int,
        default=0,
        help="If > 0, plot trailing mean sentiment over this many individual reports (chronological after trading-day alignment) on a right-hand axis. 0 = off.",
    )
    trade_grp = p.add_mutually_exclusive_group()
    trade_grp.add_argument(
        "--trade-signals",
        action="store_true",
        help="Plot BUY (^) / SELL (v) when same-day avg vs N-report rolling mean differs by ±--trade-signal-threshold. N = --rolling-sentiment-window or 10 if 0.",
    )
    trade_grp.add_argument(
        "--trade-signals-last5-mean",
        action="store_true",
        help="Plot BUY (^) if trailing mean of last 5 reports > 0, else SELL (v), at each plotted day. Mutually exclusive with --trade-signals.",
    )
    p.add_argument(
        "--trade-signal-threshold",
        type=float,
        default=0.25,
        help="With --trade-signals: band vs N-report rolling mean for BUY/SELL.",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    if args.pressure_metric and args.signals:
        print("--pressure-metric requires --from-gdelt-csv (GoldsteinScale and NumMentions).", file=sys.stderr)
        return 1
    if args.pressure_signal_csv and not args.pressure_metric:
        print("--pressure-signal-csv requires --pressure-metric.", file=sys.stderr)
        return 1
    if args.signals:
        signals = load_signals_jsonl(args.signals)
    else:
        signals = load_signals_gdelt_csv(
            args.from_gdelt_csv,
            dedupe=not args.no_dedupe,
            use_goldstein_scale=args.use_goldstein_scale,
        )
        d = "off" if args.no_dedupe else "GlobaleventID + (SQLDATE, AvgTone) + SOURCEURL"
        if args.use_goldstein_scale:
            d += " · marker score GoldsteinScale"
        elif args.pressure_metric:
            d += " · net risk signal (risk_add − α×risk_res)"
        print(f"# loaded {len(signals)} row(s) from GDELT CSV (dedupe={d})", file=sys.stderr)
    if not signals:
        print("No signals loaded.", file=sys.stderr)
        return 1

    if args.pressure_metric and (
        args.rolling_sentiment_window > 0 or args.trade_signals or args.trade_signals_last5_mean
    ):
        print(
            "# note: --pressure-metric ignores rolling window and trade-signal overlays.",
            file=sys.stderr,
        )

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

    df = fetch_daily_ohlc(args.ticker, start_ts, end_ts, auto_adjust=False)
    if df.empty:
        print(f"No price data for {args.ticker} in range {start}..{end}", file=sys.stderr)
        return 1

    price_col = "Adj Close" if "Adj Close" in df.columns else "Close"
    closes = df[price_col].dropna()
    closes.index = pd.to_datetime(closes.index)
    trade_dates = sorted({ts_to_naive_date(i) for i in closes.index})
    close_by_trade_date = {
        ts_to_naive_date(i): float(closes.loc[i]) for i in closes.index
    }

    by_day: dict[date, list[float]] = defaultdict(list)
    price_by_td: dict[date, float] = {}
    # Per-report alignment for rolling-over-reports: (aligned_td, event_date, score).
    reports_chrono: list[tuple[date, date, float]] = []

    if not args.pressure_metric:
        for sig in signals:
            td = first_trading_on_or_after(trade_dates, sig.event_date)
            if td is None:
                print(
                    f"skip: event {sig.event_date} after last {args.ticker} bar ({extras_summary(sig)})",
                    file=sys.stderr,
                )
                continue
            price = close_by_trade_date.get(td)
            if price is None:
                print(f"skip: no close for aligned {td} ({extras_summary(sig)})", file=sys.stderr)
                continue
            price_by_td[td] = price
            sc = sentiment_numeric_score(sig.sentiment_raw)
            by_day[td].append(sc)
            reports_chrono.append((td, sig.event_date, sc))
    reports_chrono.sort(key=lambda r: (r[0], r[1]))

    report_idx_last_on_day: dict[date, int] = {}
    for i, (td_aln, _, _) in enumerate(reports_chrono):
        report_idx_last_on_day[td_aln] = i

    scores_ord = [r[2] for r in reports_chrono] if reports_chrono else []

    roll_after_report: list[float] = []
    roll_window = args.rolling_sentiment_window
    use_roll_trade = not args.pressure_metric
    if use_roll_trade and args.trade_signals and roll_window <= 0:
        roll_window = 10
    if use_roll_trade and scores_ord and roll_window > 0:
        for i in range(len(scores_ord)):
            lo = max(0, i - roll_window + 1)
            chunk = scores_ord[lo : i + 1]
            roll_after_report.append(sum(chunk) / len(chunk))

    mean5_after_report: list[float] = []
    if use_roll_trade and scores_ord and args.trade_signals_last5_mean:
        for i in range(len(scores_ord)):
            lo = max(0, i - 5 + 1)
            chunk = scores_ord[lo : i + 1]
            mean5_after_report.append(sum(chunk) / len(chunk))

    xs: list[pd.Timestamp] = []
    ys: list[float] = []
    colors: list[tuple | str] = []
    edgecolors: list[str] = []
    roll_ys: list[float] = []
    roll5_ys: list[float] = []
    plotted: list[tuple[pd.Timestamp, float, float, int]] = []

    lam_decay = float(args.pressure_decay_lambda)
    alpha_net = float(args.pressure_net_alpha)
    signal_line_x: list[pd.Timestamp] = []
    signal_line_y: list[float] = []

    if args.pressure_metric:
        if lam_decay < 0:
            print("--pressure-decay-lambda must be >= 0.", file=sys.stderr)
            return 1
        decay_events = [
            (
                s.event_date,
                float(s.extras.get("_goldstein", 0.0)),
                float(s.extras.get("_num_mentions", 0) or 0),
            )
            for s in signals
        ]
        for ts in closes.index.sort_values():
            t = ts_to_naive_date(ts)
            signal_line_x.append(pd.Timestamp(ts))
            signal_line_y.append(net_risk_signal_at_t(t, decay_events, lam_decay, alpha_net))
        print(
            f"# net = risk_add(sum |GS_neg|*nm*decay) - {alpha_net}*risk_res(sum GS_pos*nm*decay); "
            f"decay=exp(-{lam_decay}*age_days) from SQLDATE.",
            file=sys.stderr,
        )
        if args.pressure_signal_csv:
            write_pressure_signal_csv(args.pressure_signal_csv, signal_line_x, signal_line_y)
            print(f"# wrote {args.pressure_signal_csv}", file=sys.stderr)
        if args.pressure_signal_csv is not None and args.out is None:
            return 0
    else:
        for td in sorted(by_day.keys()):
            scores = by_day[td]
            avg = sum(scores) / len(scores)
            n_same = len(scores)
            price = price_by_td[td]
            xpt = pd.Timestamp(td)
            _, color, _ = sentiment_style(avg)
            xs.append(xpt)
            ys.append(price)
            colors.append(color)
            edgecolors.append("black")
            plotted.append((xpt, price, avg, n_same))
            if roll_after_report:
                roll_ys.append(roll_after_report[report_idx_last_on_day[td]])
            if mean5_after_report:
                roll5_ys.append(mean5_after_report[report_idx_last_on_day[td]])

    n_events = len(plotted)
    if args.pressure_metric and signal_line_x:
        n_tick_days = len({pd.Timestamp(x).normalize() for x in signal_line_x})
        fig_w = min(24, max(12.0, 4.0 + 0.18 * max(n_tick_days, 1)))
    else:
        fig_w = min(
            24,
            max(12.0, 4.0 + 0.22 * max(len({p[0].normalize() for p in plotted}), 1)),
        )
    fig, ax = plt.subplots(figsize=(fig_w, 6))
    ax.plot(closes.index, closes.values, color="black", linewidth=1.0, label=f"{args.ticker} {price_col}")
    ax_sentiment: plt.Axes | None = None
    ax_signal: plt.Axes | None = None

    if args.pressure_metric and signal_line_x:
        ax_signal = ax.twinx()
        ax_signal.plot(
            signal_line_x,
            signal_line_y,
            color="steelblue",
            linewidth=2.0,
            alpha=0.9,
            zorder=3,
            label=f"net (λ={lam_decay}, α={alpha_net})",
        )
        ax_signal.axhline(0.0, color="steelblue", linewidth=0.5, linestyle=":", alpha=0.45)
        ax_signal.set_ylabel(
            f"net: risk_add(|GS−|×nm×dec) − {alpha_net}×risk_res(GS+×nm×dec)",
            color="steelblue",
        )
        ax_signal.tick_params(axis="y", labelcolor="steelblue")

    if xs:
        ax.scatter(
            xs,
            ys,
            c=colors,
            s=80,
            zorder=5,
            edgecolors=edgecolors,
            linewidths=0.8,
            label="events",
        )
        for xpt, ypt, avg, n_same in plotted:
            label = sentiment_annotation_label(avg)
            if n_same > 1:
                label = f"{label} ({n_same})"
            ax.annotate(
                label,
                xy=(xpt, ypt),
                xytext=(0, 7),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=max(6, min(9, 310 // max(n_events, 1))),
                color="0.12",
                zorder=6,
            )

        if args.rolling_sentiment_window > 0 and roll_ys:
            w_line = args.rolling_sentiment_window
            ax_sentiment = ax.twinx()
            ax_sentiment.plot(
                xs,
                roll_ys,
                color="steelblue",
                linewidth=1.6,
                alpha=0.9,
                marker="o",
                markersize=4,
                zorder=4,
                label=f"sentiment {w_line}-report rolling avg",
            )
            ax_sentiment.axhline(0.0, color="steelblue", linewidth=0.6, linestyle=":", alpha=0.5)
            ax_sentiment.set_ylabel(f"Sentiment (rolling mean · last {w_line} reports)", color="steelblue")
            ax_sentiment.tick_params(axis="y", labelcolor="steelblue")
            ax_sentiment.set_ylim(-1.05, 1.05)

        if args.trade_signals and roll_ys and len(roll_ys) == len(plotted):
            thr = args.trade_signal_threshold
            w_base = args.rolling_sentiment_window if args.rolling_sentiment_window > 0 else roll_window
            buy_x: list[pd.Timestamp] = []
            buy_y: list[float] = []
            sell_x: list[pd.Timestamp] = []
            sell_y: list[float] = []
            for i, (xpt, ypt, day_avg, _) in enumerate(plotted):
                roll = roll_ys[i]
                if day_avg > roll + thr:
                    buy_x.append(xpt)
                    buy_y.append(ypt)
                elif day_avg < roll - thr:
                    sell_x.append(xpt)
                    sell_y.append(ypt)
            if buy_x:
                ax.scatter(
                    buy_x,
                    buy_y,
                    marker="^",
                    s=160,
                    c="lime",
                    edgecolors="darkgreen",
                    linewidths=0.9,
                    zorder=8,
                    label=f"BUY (day avg > {w_base}r roll + {thr:g})",
                )
            if sell_x:
                ax.scatter(
                    sell_x,
                    sell_y,
                    marker="v",
                    s=160,
                    c="#ff6b6b",
                    edgecolors="darkred",
                    linewidths=0.9,
                    zorder=8,
                    label=f"SELL (day avg < {w_base}r roll − {thr:g})",
                )

        elif args.trade_signals_last5_mean and roll5_ys and len(roll5_ys) == len(plotted):
            buy_x5: list[pd.Timestamp] = []
            buy_y5: list[float] = []
            sell_x5: list[pd.Timestamp] = []
            sell_y5: list[float] = []
            for i, (xpt, ypt, _, _) in enumerate(plotted):
                m5 = roll5_ys[i]
                if m5 > 0:
                    buy_x5.append(xpt)
                    buy_y5.append(ypt)
                else:
                    sell_x5.append(xpt)
                    sell_y5.append(ypt)
            if buy_x5:
                ax.scatter(
                    buy_x5,
                    buy_y5,
                    marker="^",
                    s=160,
                    c="lime",
                    edgecolors="darkgreen",
                    linewidths=0.9,
                    zorder=8,
                    label="BUY (mean last 5 reports > 0)",
                )
            if sell_x5:
                ax.scatter(
                    sell_x5,
                    sell_y5,
                    marker="v",
                    s=160,
                    c="#ff6b6b",
                    edgecolors="darkred",
                    linewidths=0.9,
                    zorder=8,
                    label="SELL (mean last 5 reports ≤ 0)",
                )

    if args.from_gdelt_csv:
        if args.pressure_metric:
            title_src = (
                f"GDELT net risk (λ={lam_decay}, α={alpha_net}; age = calendar days from SQLDATE)"
            )
        elif args.use_goldstein_scale:
            title_src = "GDELT events (GoldsteinScale color)"
        else:
            title_src = "GDELT events (AvgTone color)"
    else:
        title_src = "triggered events"
    title_suffix = (
        ""
        if args.pressure_metric
        else " (aligned: next trading day if non-session)"
    )
    ax.set_title(f"{args.ticker} daily with {title_src}{title_suffix}")
    ax.set_ylabel(price_col)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))

    if plotted:
        unique_x = sorted({p[0].normalize() for p in plotted})
        ax.set_xticks(unique_x)
        ax.set_xticklabels(
            [t.strftime("%Y-%m-%d") for t in unique_x],
            rotation=55,
            ha="right",
            fontsize=max(6, min(9, 420 // max(len(unique_x), 1))),
        )
        left = min(pd.Timestamp(closes.index.min()), min(unique_x)) - pd.Timedelta(days=1)
        right = max(pd.Timestamp(closes.index.max()), max(unique_x)) + pd.Timedelta(days=1)
        ax.set_xlim(left, right)
    elif args.pressure_metric and signal_line_x:
        unique_x = sorted({pd.Timestamp(x).normalize() for x in signal_line_x})
        ax.set_xticks(unique_x)
        ax.set_xticklabels(
            [t.strftime("%Y-%m-%d") for t in unique_x],
            rotation=55,
            ha="right",
            fontsize=max(6, min(9, 420 // max(len(unique_x), 1))),
        )
        left = min(pd.Timestamp(closes.index.min()), min(unique_x)) - pd.Timedelta(days=1)
        right = max(pd.Timestamp(closes.index.max()), max(unique_x)) + pd.Timedelta(days=1)
        ax.set_xlim(left, right)
    else:
        ax.xaxis.set_major_locator(mdates.AutoDateLocator())
        fig.autofmt_xdate()

    ax.grid(True, alpha=0.25)
    h1, l1 = ax.get_legend_handles_labels()
    extra_ax = ax_sentiment if ax_sentiment is not None else ax_signal
    if extra_ax is not None:
        h2, l2 = extra_ax.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="upper left")
    else:
        ax.legend(loc="upper left")

    fig.tight_layout()
    if plotted:
        fig.subplots_adjust(bottom=min(0.42, 0.16 + 0.004 * len({p[0].normalize() for p in plotted})))
    elif args.pressure_metric and signal_line_x:
        nu = len({pd.Timestamp(x).normalize() for x in signal_line_x})
        fig.subplots_adjust(bottom=min(0.42, 0.16 + 0.004 * max(nu, 1)))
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
    if sig.extras.get("source_event_id"):
        parts.append(f"id={sig.extras['source_event_id']}")
    elif sig.extras.get("GlobaleventID"):
        parts.append(f"id={sig.extras['GlobaleventID']}")
    if "summary" in sig.extras:
        parts.append(str(sig.extras["summary"])[:60])
    return " ".join(parts) if parts else "(no id/summary)"


if __name__ == "__main__":
    raise SystemExit(main())
