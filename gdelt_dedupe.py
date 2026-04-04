"""Shared GDELT CSV dedupe rules (used by plot_spy_signals and dedupe_gdelt_csv)."""

from __future__ import annotations


def row_get(row: dict[str, str], *keys: str) -> str:
    for k in keys:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            return str(row[k]).strip()
    lower = {a.lower(): b for a, b in row.items()}
    for k in keys:
        lk = k.lower()
        if lk in lower and str(lower[lk]).strip() != "":
            return str(lower[lk]).strip()
    return ""


def row_mentions(row: dict[str, str]) -> int:
    try:
        return int(float(row_get(row, "NumMentions", "nummentions") or "0"))
    except (TypeError, ValueError):
        return 0


def avgtone_rounded_key(row: dict[str, str]) -> float:
    raw = row_get(row, "AvgTone", "avgtone") or "0"
    try:
        return round(float(raw), 6)
    except (TypeError, ValueError):
        return 0.0


def source_url_key(row: dict[str, str]) -> str:
    """Normalized SOURCEURL for dedupe (strip + lower); empty if missing."""
    u = row_get(row, "SOURCEURL", "sourceurl")
    return u.strip().lower() if u else ""


def dedupe_gdelt_event_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """
    (1) One row per GlobaleventID — keep highest NumMentions (rows without ID dropped).
    (2) One row per (SQLDATE, AvgTone at 6 dp) — keep highest NumMentions.
    (3) One row per non-empty SOURCEURL (normalized) — keep highest NumMentions; rows with
        no URL skip this step.
    """
    best_gid: dict[str, dict[str, str]] = {}
    for r in rows:
        gid = row_get(r, "GlobaleventID", "globaleventid")
        if not gid:
            continue
        cur = best_gid.get(gid)
        if cur is None or row_mentions(r) > row_mentions(cur):
            best_gid[gid] = r
    rows = list(best_gid.values())

    by_day_tone: dict[tuple[str, float], dict[str, str]] = {}
    for r in rows:
        sd = row_get(r, "SQLDATE", "sqldate")
        if not sd:
            continue
        key = (sd.strip(), avgtone_rounded_key(r))
        cur = by_day_tone.get(key)
        if cur is None or row_mentions(r) > row_mentions(cur):
            by_day_tone[key] = r
    rows = list(by_day_tone.values())

    no_url: list[dict[str, str]] = []
    best_url: dict[str, dict[str, str]] = {}
    for r in rows:
        uk = source_url_key(r)
        if not uk:
            no_url.append(r)
            continue
        cur = best_url.get(uk)
        if cur is None or row_mentions(r) > row_mentions(cur):
            best_url[uk] = r
    return no_url + list(best_url.values())
