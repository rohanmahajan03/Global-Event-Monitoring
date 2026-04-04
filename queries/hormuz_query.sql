-- -- Hormuz / Gulf transport-disruption-oriented events (BigQuery GDELT 2.0).
-- --
-- -- Mental model:
-- --   ActionGeo_*  = regional geofence (where the coded action is placed).
-- --   SOURCEURL    = article slug/path (disruption / maritime mechanics in the URL).
-- --   GKG (via eventmentions) = story themes, orgs, locations (tanker, escort, UKMTO, etc.).
-- --
-- -- Aim: events that reflect transport / shipping risk mechanics, not location alone.
-- -- Geography is broad (Gulf states + Hormuz-adjacent sea names); topic leg requires
-- -- disruption-related URL tokens OR matching GKG maritime / risk themes.
-- -- QuadClass: only 2 (material cooperation) and 4 (material conflict); excludes verbal 1/3.
-- --
-- -- Join: events_partitioned -> eventmentions_partitioned -> gkg_partitioned.
-- -- Do not reference e.* inside the innermost GKG subquery (BigQuery correlation limits).
-- -- Keep SOURCEURL / ActionGeo filters on the outer events alias only.
-- --
-- -- Parameters (set by run_gdelt_query.py):
-- --   @start_sql_date  INT64  YYYYMMDD
-- --   @end_sql_date    INT64  YYYYMMDD
-- --
-- -- If BigQuery errors on eventmentions ID column, try m.GlobaleventID instead of m.GlobalEventID.

-- SELECT
--   e.SQLDATE,
--   e.GlobaleventID,
--   e.Actor1Name,
--   e.Actor1CountryCode,
--   e.Actor2Name,
--   e.Actor2CountryCode,
--   e.EventCode,
--   e.QuadClass,
--   e.GoldsteinScale,
--   e.AvgTone,
--   e.ActionGeo_FullName,
--   e.ActionGeo_CountryCode,
--   e.ActionGeo_Lat,
--   e.ActionGeo_Long,
--   e.NumMentions,
--   e.NumSources,
--   e.SOURCEURL
-- FROM `gdelt-bq.gdeltv2.events_partitioned` AS e
-- WHERE
--   e._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
--   AND e._PARTITIONTIME < TIMESTAMP_ADD(
--     TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
--     INTERVAL 1 DAY
--   )
--   AND e.SQLDATE BETWEEN @start_sql_date AND @end_sql_date
--   AND e.QuadClass IN (2, 4)
--   -- (1) Regional geofence: Hormuz / Gulf / Arabian Sea approaches + key state codes (FIPS + ISO)
--   AND (
--     REGEXP_CONTAINS(
--       LOWER(COALESCE(e.ActionGeo_FullName, '')),
--       r'hormuz|persian gulf|gulf of oman|fujairah|bandar abbas|arabian sea'
--     )
--     OR e.ActionGeo_CountryCode IN (
--       'IR',
--       'IRN',
--       'MU',
--       'OMN',
--       'AE',
--       'ARE',
--       'BA',
--       'BHR',
--       'QA',
--       'QAT'
--     )
--   )
--   -- (2) Transport disruption / maritime risk: URL cues OR GKG themes / orgs / locations
--   AND (
--     REGEXP_CONTAINS(
--       LOWER(COALESCE(e.SOURCEURL, '')),
--       r'hormuz|tanker|oil\s*tanker|merchant\s+vessel|merchant-vessel|shipping|shipping\s+lane|shipping-lane|maritime|escort|seizure|seized|mine|mines|mining|naval|naval\s+deployment|carrier\s+group|carrier-group|irgc|irgc\s+navy|ukmto|transit\s+warning|strait\s+closure|closure\s+threat|insurance\s+premium|insurance-premium|convoy|blockade|choking|chokepoint'
--     )
--     OR EXISTS (
--       SELECT
--         1
--       FROM `gdelt-bq.gdeltv2.eventmentions_partitioned` AS m
--       WHERE
--         m.GlobalEventID = e.GlobaleventID
--         AND m._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
--         AND m._PARTITIONTIME < TIMESTAMP_ADD(
--           TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
--           INTERVAL 1 DAY
--         )
--         AND m.InRawText = 1
--         AND COALESCE(m.Confidence, 0) >= 65
--         AND EXISTS (
--           SELECT
--             1
--           FROM `gdelt-bq.gdeltv2.gkg_partitioned` AS g
--           WHERE
--             g.DocumentIdentifier = m.MentionIdentifier
--             AND g._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
--             AND g._PARTITIONTIME < TIMESTAMP_ADD(
--               TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
--               INTERVAL 1 DAY
--             )
--             AND g.DATE >= @start_sql_date * 1000000
--             AND g.DATE <= @end_sql_date * 1000000 + 235959
--             AND g.V2Themes IS NOT NULL
--             AND (
--               REGEXP_CONTAINS(UPPER(g.V2Themes), r'HORMUZ')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'PERSIAN[_\s]?GULF')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'GULF[_\s]?OF[_\s]?OMAN')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'ARABIAN[_\s]?SEA')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'TANKER')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'SHIPPING|SHIPPING[_\s]?LANE')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'MARITIME')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'NAVAL|NAVY')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'ESCORT|SEIZURE|MINE|MINES')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'CARRIER|DEPLOYMENT|TRANSIT')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'INSURANCE|PREMIUM')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'UKMTO|STRAIT|CLOSURE|BLOCKADE')
--               OR REGEXP_CONTAINS(UPPER(g.V2Themes), r'FUJAIRAH|FUJAI')
--               OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Organizations, '')), r'IRGC|NAVY|UKMTO|COAST[_\s]?GUARD|MERCHANT[_\s]?MARINE')
--               OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Locations, '')), r'HORMUZ|FUJAIRAH|BANDAR|OMAN|PERSIAN|GULF[_\s]?OF[_\s]?OMAN|ARABIAN')
--             )
--         )
--     )
--   )
--   AND e.NumMentions <= 30 AND e.NumMentions >= 5
--   AND e.NumSources >= 3
-- ORDER BY
--   e.SQLDATE ASC,
--   e.NumMentions DESC;

-- Hormuz / Gulf shipping-risk events (balanced precision/recall)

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

  -- Balanced geofence:
  AND (
    REGEXP_CONTAINS(
      LOWER(COALESCE(e.ActionGeo_FullName, '')),
      r'strait of hormuz|hormuz|gulf of oman|fujairah|bandar abbas|persian gulf'
    )
    OR (
      e.ActionGeo_CountryCode IN ('IR', 'IRN', 'OMN', 'AE', 'ARE')
      AND REGEXP_CONTAINS(
        LOWER(COALESCE(e.SOURCEURL, '')),
        r'tanker|merchant|escort|seizure|seized|mine|mines|ukmto|transit|closure|blockade|chokepoint|hormuz'
      )
    )
  )

  -- Looser visibility thresholds
  AND e.NumMentions BETWEEN 5 AND 40
  AND e.NumSources >= 2

  -- No hard EventCode filter for now

  AND (
    REGEXP_CONTAINS(
      LOWER(COALESCE(e.SOURCEURL, '')),
      r'hormuz|tanker|oil[-_]?tanker|merchant[-_\s]?vessel|escort|seizure|seized|mine|mines|ukmto|transit[-_\s]?warning|closure[-_\s]?threat|blockade|chokepoint'
    )
    OR EXISTS (
      SELECT 1
      FROM `gdelt-bq.gdeltv2.eventmentions_partitioned` AS m
      WHERE
        m.GlobalEventID = e.GlobaleventID
        AND m._PARTITIONTIME >= TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@start_sql_date AS STRING), 8, '0')))
        AND m._PARTITIONTIME < TIMESTAMP_ADD(
          TIMESTAMP(PARSE_DATE('%Y%m%d', LPAD(CAST(@end_sql_date AS STRING), 8, '0'))),
          INTERVAL 1 DAY
        )
        AND m.InRawText = 1
        AND COALESCE(m.Confidence, 0) >= 40
        AND EXISTS (
          SELECT 1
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
            AND (
              REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'HORMUZ')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'GULF[_\s]?OF[_\s]?OMAN')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'PERSIAN[_\s]?GULF')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'TANKER')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'ESCORT')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'SEIZURE|SEIZED')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'MINE|MINES')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'UKMTO')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Themes, '')), r'CLOSURE|BLOCKADE|CHOKEPOINT')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Organizations, '')), r'IRGC|IRGC[_\s]?NAVY|UKMTO|COAST[_\s]?GUARD')
              OR REGEXP_CONTAINS(UPPER(COALESCE(g.V2Locations, '')), r'HORMUZ|FUJAIRAH|BANDAR[_\s]?ABBAS|GULF[_\s]?OF[_\s]?OMAN|PERSIAN[_\s]?GULF')
            )
        )
    )
  )
ORDER BY
  e.SQLDATE ASC,
  e.NumMentions DESC;
