-- Abqaiq–Khurais / Saudi Aramco strikes (Sept 2019) — GDELT events (BigQuery).
-- Same join pattern as backtests/covid_2020_2023/queries/covid_events.sql.
--
-- IMPORTANT: Do not reference ``e.*`` inside the innermost EXISTS (gkg) subquery — BigQuery
-- rejects that correlated shape. Keep ``e.SOURCEURL`` filters in the outer WHERE only.
--
-- Suggested window: 2019-08-15 .. 2019-10-15 (via run_gdelt_query.py --start-date / --end-date).
--
-- ActionGeo is not US-only: US + Saudi / Yemen / Iran / Gulf / Iraq (2- and 3-letter codes).
-- To include all countries, remove the ``ActionGeo_CountryCode IN (...)`` predicate.
--
-- Parameters (set by run_gdelt_query.py):
--   @start_sql_date  INT64  YYYYMMDD
--   @end_sql_date    INT64  YYYYMMDD
--
-- If BigQuery errors on eventmentions ID column, try renaming m.GlobalEventID to
-- m.GlobaleventID to match your dataset schema.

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
  -- FIPS-style (US, SA, …) and ISO-style (SAU, YEM, …) both appear in GDELT exports; list both.
  AND e.ActionGeo_CountryCode IN (
    'US',
    'SA',
    'SAU',
    'YM',
    'YEM',
    'IR',
    'IRN',
    'AE',
    'ARE',
    'KU',
    'KWT',
    'QA',
    'QAT',
    'BA',
    'BHR',
    'MU',
    'OMN',
    'IZ',
    'IRQ'
  )
  AND e.NumMentions >= 20
  AND e.NumSources >= 3
  AND REGEXP_CONTAINS(
    LOWER(COALESCE(e.SOURCEURL, '')),
    r'abqaiq|khurais|saudi\s*aramco|aramco.{0,50}attack|attack.{0,50}aramco|drone.{0,40}(aramco|abqaiq|saudi.{0,20}oil|oil.{0,20}saudi)|houthi.{0,50}(aramco|abqaiq|saudi.{0,20}oil)|oil.{0,30}(facility|plant|field).{0,30}saudi|saudi.{0,30}oil.{0,30}attack'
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
            REGEXP_CONTAINS(UPPER(g.V2Themes), r'ABQAIQ')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'KHURAIS')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'ARAMCO')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'HOUTHI')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'DRONE[_\s]?STRIKE')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'SAUDI[_\s]?OIL')
            OR (
              REGEXP_CONTAINS(UPPER(g.V2Themes), r'SAUDI')
              AND REGEXP_CONTAINS(UPPER(g.V2Themes), r'OIL')
            )
            OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Organizations, '')), r'ARAMCO|HOUTHI|SAUDI ARAMCO')
            OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Locations, '')), r'ABQAIQ|KHURAIS|BUQAYQ')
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
