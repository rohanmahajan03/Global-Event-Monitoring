#!/usr/bin/env bash
# COVID GDELT → deduped CSV → SPY overlay. Edit the three variables, then:
#   bash backtests/covid_2020_2023/run_covid_backtest.sh
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

# Phase A trial example:
# START_DATE="2020-03-01"
# END_DATE="2020-04-30"
# OUT_STEM="covid_events_trial"

# Phase B full example:
START_DATE="${START_DATE:-2020-01-01}"
END_DATE="${END_DATE:-2023-05-31}"
OUT_STEM="${OUT_STEM:-covid_events_full}"

SQL="backtests/covid_2020_2023/queries/covid_events.sql"
RAW="backtests/covid_2020_2023/data/${OUT_STEM}.csv"
DEDUPED="backtests/covid_2020_2023/data/${OUT_STEM}_deduped.csv"
PNG="backtests/covid_2020_2023/data/${OUT_STEM}_spy_overlay.png"

MAX_ROWS="${MAX_ROWS:-0}"
ROLLING_SENTIMENT_WINDOW="${ROLLING_SENTIMENT_WINDOW:-10}"
TRADE_SIGNALS="${TRADE_SIGNALS:-1}"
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

echo "Done: $RAW → $DEDUPED → $PNG"

# Optional second figure: BUY if trailing mean of last 5 reports > 0, else SELL (no vs-rolling rule).
#   LAST5_GRAPH=1 bash backtests/covid_2020_2023/run_covid_backtest.sh
if [ "${LAST5_GRAPH:-0}" = "1" ]; then
  PNG5="${PNG%.png}_last5mean.png"
  python3 plot_spy_signals.py \
    --from-gdelt-csv "$DEDUPED" \
    --start "$START_DATE" \
    --end "$END_DATE" \
    --rolling-sentiment-window "${ROLLING_SENTIMENT_WINDOW}" \
    --trade-signals-last5-mean \
    -o "$PNG5"
  echo "Also: $PNG5 (last-5-mean sign rule)"
fi
