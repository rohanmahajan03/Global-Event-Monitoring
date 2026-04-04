-- Persian Gulf tanker incidents (May–July 2019) — GDELT events (BigQuery).
-- Fujairah-area sabotage, Gulf of Oman attacks, Hormuz / Stena Impero tensions.
-- Same join pattern as backtests/abqaiq_khurais_2019/queries/abqaiq_khurais_events.sql.
--
-- IMPORTANT: Do not reference ``e.*`` inside the innermost EXISTS (gkg) subquery — BigQuery
-- rejects that correlated shape. Keep ``e.SOURCEURL`` filters in the outer WHERE only.
--
-- Suggested window: 2019-05-01 .. 2019-07-31 (via run_gdelt_query.py --start-date / --end-date).
--
-- ActionGeo: US + Gulf states + neighbors + UK (Stena Impero coverage). 2- and 3-letter codes.
-- QuadClass: only 2 (material cooperation) and 4 (material conflict); excludes verbal 1/3.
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
  AND e.QuadClass IN (2, 4)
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
    'IRQ',
    'GB',
    'GBR'
  )
  AND e.NumMentions >= 20
  AND e.NumSources >= 3
  AND REGEXP_CONTAINS(
    LOWER(COALESCE(e.SOURCEURL, '')),
    r'oil\s*tanker|tanker|stena|kokuka|front\s*altair|fujairah|strait\s*of\s*hormuz|hormuz|gulf\s*of\s*oman|persian\s*gulf.{0,50}(tanker|ship|vessel|attack|seizure|tension)|seizure.{0,40}(tanker|ship|tankers|iran|british)|sabotage.{0,40}(tanker|ship|vessel|tankers|fujairah|gulf)|maritime.{0,40}(attack|security|tension|incident)|shipping.{0,30}(gulf|hormuz|oman|iran)|vessel.{0,40}(hormuz|oman|gulf|iran|attack)'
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
            REGEXP_CONTAINS(UPPER(g.V2Themes), r'HORMUZ')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'FUJAIRAH|FUJAI')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'GULF[_\s]?OF[_\s]?OMAN')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'TANKER')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'MARITIME')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'SHIPPING')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'STRAIT')
            OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'PERSIAN[_\s]?GULF')
            OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Organizations, '')), r'STENA|IRGC|IRANIAN[_\s]?REVOLUTIONARY')
            OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Locations, '')), r'HORMUZ|FUJAIRAH|OMAN|PERSIAN')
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
