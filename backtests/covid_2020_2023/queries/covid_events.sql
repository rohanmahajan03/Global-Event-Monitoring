-- COVID-themed GDELT events (BigQuery): same columns as queries/example_last_90d_geo_only.sql.
-- Join path: gkg_partitioned -> eventmentions_partitioned -> events_partitioned.
--
-- Scaling (important):
--   * Result row count scales ~linearly with calendar days if filters stay fixed: e.g.
--     ~115 rows in 60d → on the order of ~2k rows over ~3y after dedupe — not millions.
--   * BigQuery *bytes scanned* grows with the date window because three huge tables are
--     touched per slice. Tighter WHERE clauses help the optimizer prune partitions; there is
--     no cheap “full history” path for this join pattern — run a trial month, check stderr
--     bytes, then scale — or shorten the window.
--
-- Design notes:
--   - V2Themes: REGEXP_CONTAINS(UPPER(V2Themes), …) on coronavirus / covid-19 / sars-cov /
--     novel_coronavirus tokens (no bare '%COVID%').
--   - SOURCEURL must mention pandemic-related terms (slug/path). Drops many spurious events
--     where ActionGeo is US but the article URL is clearly not COVID (e.g. primary/voting).
--     Comment this predicate out if recall is too low.
--   - eventmentions: InRawText = 1, higher Confidence, stricter NumMentions / NumSources on e.
--   - QUALIFY: small per-SQLDATE cap keeps overlays readable and bounds worst-case row count.
--   - ActionGeo_CountryCode = 'US' (remove for global).
--
-- Parameters (scalar, set by run_gdelt_query.py):
--   @start_sql_date  INT64  YYYYMMDD
--   @end_sql_date    INT64  YYYYMMDD
--
-- Tunables (literals in this file):
--   - Per-day cap in QUALIFY (below): raise for denser series; lower for fewer points.
--   - NumMentions / NumSources / m.Confidence thresholds
--
-- If BigQuery errors on eventmentions ID column, try renaming m.GlobalEventID to
-- m.GlobaleventID to match your dataset schema.
--
-- -----------------------------------------------------------------------------
-- Phase A — trial (cheap): narrow window + optional --max-rows
--   python run_gdelt_query.py --sql backtests/covid_2020_2023/queries/covid_events.sql \
--     --start-date 2020-03-01 --end-date 2020-04-30 \
--     -o backtests/covid_2020_2023/data/covid_events_trial.csv --max-rows 10000
--   python dedupe_gdelt_csv.py -i backtests/covid_2020_2023/data/covid_events_trial.csv \
--     -o backtests/covid_2020_2023/data/covid_events_trial_deduped.csv
--   python plot_spy_signals.py --from-gdelt-csv backtests/covid_2020_2023/data/covid_events_trial_deduped.csv \
--     --start 2020-03-01 --end 2020-04-30 -o backtests/covid_2020_2023/data/spy_overlay_trial.png
--
-- Phase B — full backtest (multi-year; watch bytes processed):
--   ... --start-date 2020-01-01 --end-date 2023-05-31 \
--     -o backtests/covid_2020_2023/data/covid_events_full.csv --max-rows 0
-- -----------------------------------------------------------------------------

SELECT
  e.SQLDATE,
  e.GlobaleventID,
  e.Actor1Name,
  e.Actor1CountryCode,
  e.Actor2Name,
  e.Actor2CountryCode,
  e.EventCode,
  e.QuadClass,
  e.GoldsteinScale,
  e.AvgTone,
  e.ActionGeo_FullName,
  e.ActionGeo_CountryCode,
  e.ActionGeo_Lat,
  e.ActionGeo_Long,
  e.NumMentions,
  e.NumSources,
  e.SOURCEURL
FROM `gdelt-bq.gdeltv2.events_partitioned` AS e
WHERE
  e._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
  AND e._PARTITIONTIME < TIMESTAMP_ADD(
    TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
    INTERVAL 1 DAY
  )
  AND e.SQLDATE BETWEEN @start_sql_date AND @end_sql_date
  AND e.ActionGeo_CountryCode = 'US'
  AND e.NumMentions >= 100
  AND e.NumSources >= 10
  AND REGEXP_CONTAINS(
    LOWER(COALESCE(e.SOURCEURL, '')),
    r'coronavirus|covid[-_]?19|covid19|ncov|pandemic|sars[-_]?cov|quarantine|lockdown'
  )
  AND EXISTS (
    SELECT
      1
    FROM `gdelt-bq.gdeltv2.eventmentions_partitioned` AS m
    WHERE
      m.GlobalEventID = e.GlobaleventID
      AND m._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
      AND m._PARTITIONTIME < TIMESTAMP_ADD(
        TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
        INTERVAL 1 DAY
      )
      AND m.InRawText = 1
      AND COALESCE(m.Confidence, 0) >= 65
      AND EXISTS (
        SELECT
          1
        FROM `gdelt-bq.gdeltv2.gkg_partitioned` AS g
        WHERE
          g.DocumentIdentifier = m.MentionIdentifier
          AND g._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
          AND g._PARTITIONTIME < TIMESTAMP_ADD(
            TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
            INTERVAL 1 DAY
          )
          AND g.DATE >= @start_sql_date * 1000000
          AND g.DATE <= @end_sql_date * 1000000 + 235959
          AND g.V2Themes IS NOT NULL
          AND (
            REGEXP_CONTAINS(UPPER(g.V2Themes), r'CORONAVIRUS')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'COVID[-_\s]?19')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'COVID19')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'SARS[-_]?COV')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'NOVEL[-_\s]?CORONAVIRUS')
          )
      )
  )
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY e.SQLDATE
  ORDER BY
    e.NumMentions DESC
) <= 40
ORDER BY
  e.SQLDATE ASC,
  e.NumMentions DESC;
