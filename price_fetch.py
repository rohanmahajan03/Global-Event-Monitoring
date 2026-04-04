"""
Daily OHLC fetch for backtests / plots. Tries Yahoo (yfinance) with retries, then Stooq CSV
for US symbols when Yahoo returns empty or raises (transient API quirks, TLS, etc.).
"""

from __future__ import annotations

import time
from datetime import date

import pandas as pd
import yfinance as yf


def _normalize_yahoo_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df = df.droplevel(1, axis=1) if df.columns.nlevels > 1 else df
    if df.index.tz is not None:
        df = df.copy()
        df.index = df.index.tz_localize(None)
    return df


def _fetch_yahoo_download(
    ticker: str,
    start_s: str,
    end_s: str,
    *,
    auto_adjust: bool,
) -> pd.DataFrame:
    df = yf.download(
        ticker,
        start=start_s,
        end=end_s,
        interval="1d",
        progress=False,
        auto_adjust=auto_adjust,
        threads=False,
    )
    return _normalize_yahoo_df(df)


def _stooq_symbol(ticker: str) -> str | None:
    t = ticker.strip().upper()
    if not t.replace(".", "").isalnum():
        return None
    if "." in t:
        return t.lower()
    return f"{t.lower()}.us"


def _fetch_stooq_daily(ticker: str, start_d: date, end_d: date) -> pd.DataFrame:
    sym = _stooq_symbol(ticker)
    if sym is None:
        return pd.DataFrame()
    url = f"https://stooq.com/q/d/l/?s={sym}&i=d"
    try:
        raw = pd.read_csv(url, parse_dates=["Date"])
    except Exception:
        return pd.DataFrame()
    if raw.empty or "Close" not in raw.columns:
        return pd.DataFrame()
    raw = raw.set_index("Date").sort_index()
    raw.index = pd.to_datetime(raw.index).normalize()
    start_ts = pd.Timestamp(start_d)
    end_ts = pd.Timestamp(end_d)
    raw = raw.loc[(raw.index >= start_ts) & (raw.index < end_ts)]
    if raw.empty:
        return pd.DataFrame()
    out = raw
    if "Adj Close" not in out.columns:
        out = out.copy()
        out["Adj Close"] = out["Close"]
    return out


def fetch_daily_ohlc(
    ticker: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    auto_adjust: bool = False,
    retries: int = 3,
    retry_sleep_s: float = 1.5,
) -> pd.DataFrame:
    """
    Inclusive start, exclusive end (same convention as yfinance ``end``).
    Returns columns including Open, Close, and Adj Close (Stooq uses Close for both when needed).
    """
    start_s = pd.Timestamp(start).strftime("%Y-%m-%d")
    end_s = pd.Timestamp(end).strftime("%Y-%m-%d")
    start_d = pd.Timestamp(start).date()
    end_d = pd.Timestamp(end).date()

    for attempt in range(retries):
        try:
            df = _fetch_yahoo_download(ticker, start_s, end_s, auto_adjust=auto_adjust)
            if not df.empty:
                return df
        except Exception:
            pass
        if attempt + 1 < retries:
            time.sleep(retry_sleep_s)

    df = _fetch_stooq_daily(ticker, start_d, end_d)
    if not df.empty:
        return df

    return pd.DataFrame()
