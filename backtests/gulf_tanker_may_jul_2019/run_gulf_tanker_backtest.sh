#!/usr/bin/env bash
# Persian Gulf tanker incidents (May–July 2019) GDELT → deduped CSV → SPY overlay + Brent (BZ=F) with pressure metric.
# Default window: 2019-05-01 .. 2019-07-31
#
#   bash backtests/gulf_tanker_may_jul_2019/run_gulf_tanker_backtest.sh
#
# Match Abqaiq λ/α for comparability, e.g.:
#   PRESSURE_DECAY_LAMBDA=0.4 PRESSURE_NET_ALPHA=1 bash backtests/gulf_tanker_may_jul_2019/run_gulf_tanker_backtest.sh
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

START_DATE="${START_DATE:-2019-05-01}"
END_DATE="${END_DATE:-2019-08-15}"
OUT_STEM="${OUT_STEM:-gulf_tanker_events}"

SQL="backtests/gulf_tanker_may_jul_2019/queries/gulf_tanker_events.sql"
RAW="backtests/gulf_tanker_may_jul_2019/data/${OUT_STEM}.csv"
DEDUPED="backtests/gulf_tanker_may_jul_2019/data/${OUT_STEM}_deduped.csv"
PNG="backtests/gulf_tanker_may_jul_2019/out/${OUT_STEM}_spy_overlay.png"
PNG_BRENT_PRESSURE="backtests/gulf_tanker_may_jul_2019/out/${OUT_STEM}_brent_overlay_pressure.png"
PRESSURE_SIGNAL_CSV="${PRESSURE_SIGNAL_CSV:-backtests/gulf_tanker_may_jul_2019/data/out/${OUT_STEM}_net_signal.csv}"

MAX_ROWS="${MAX_ROWS:-0}"
PRESSURE_DECAY_LAMBDA="${PRESSURE_DECAY_LAMBDA:-0.1}"
PRESSURE_NET_ALPHA="${PRESSURE_NET_ALPHA:-1.0}"
ROLLING_SENTIMENT_WINDOW="${ROLLING_SENTIMENT_WINDOW:-0}"
TRADE_SIGNALS="${TRADE_SIGNALS:-0}"
TRADE_SIGNAL_THRESHOLD="${TRADE_SIGNAL_THRESHOLD:-0.25}"

python3 run_gdelt_query.py \
  --sql "$SQL" \
  --start-date "$START_DATE" \
  --end-date "$END_DATE" \
  -o "$RAW" \
  --max-rows "$MAX_ROWS"

python3 dedupe_gdelt_csv.py -i "$RAW" -o "$DEDUPED"

PLOT_EXTRA=()
if [ "${TRADE_SIGNALS}" != "0" ]; then
  PLOT_EXTRA+=(--trade-signals --trade-signal-threshold "${TRADE_SIGNAL_THRESHOLD}")
fi

python3 plot_spy_signals.py \
  --from-gdelt-csv "$DEDUPED" \
  --start "$START_DATE" \
  --end "$END_DATE" \
  --rolling-sentiment-window "$ROLLING_SENTIMENT_WINDOW" \
  "${PLOT_EXTRA[@]}" \
  -o "$PNG"

python3 plot_spy_signals.py \
  --from-gdelt-csv "$DEDUPED" \
  --ticker BZ=F \
  --pressure-metric \
  --pressure-decay-lambda "$PRESSURE_DECAY_LAMBDA" \
  --pressure-net-alpha "$PRESSURE_NET_ALPHA" \
  --pressure-signal-csv "$PRESSURE_SIGNAL_CSV" \
  --start "$START_DATE" \
  --end "$END_DATE" \
  --rolling-sentiment-window "$ROLLING_SENTIMENT_WINDOW" \
  "${PLOT_EXTRA[@]}" \
  -o "$PNG_BRENT_PRESSURE"

echo "Done: $RAW → $DEDUPED → $PNG (SPY), $PNG_BRENT_PRESSURE + $PRESSURE_SIGNAL_CSV (Brent net signal)"

if [ "${LAST5_GRAPH:-0}" = "1" ]; then
  PNG5="${PNG%.png}_last5mean.png"
  python3 plot_spy_signals.py \
    --from-gdelt-csv "$DEDUPED" \
    --start "$START_DATE" \
    --end "$END_DATE" \
    --rolling-sentiment-window "${ROLLING_SENTIMENT_WINDOW:-10}" \
    --trade-signals-last5-mean \
    -o "$PNG5"
  echo "Also: $PNG5 (last-5-mean sign rule)"
fi
