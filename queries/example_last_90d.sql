-- GDELT 2.0 Events (BigQuery public dataset)
-- Narrow example: Hormuz/Gulf-adjacent *place* text + conflict-ish CAMEO + media breadth.
-- Widen by dropping CAMEO/QuadClass/NumSources or raising LIMIT. SQLDATE is YYYYMMDD (INT64).

SELECT
  SQLDATE,
  GlobaleventID,
  Actor1Name,
  Actor1CountryCode,
  Actor2Name,
  Actor2CountryCode,
  EventCode,
  QuadClass,
  GoldsteinScale,
  AvgTone,
  ActionGeo_FullName,
  ActionGeo_CountryCode,
  ActionGeo_Lat,
  ActionGeo_Long,
  NumMentions,
  NumSources,
  SOURCEURL
FROM `gdelt-bq.gdeltv2.events`
WHERE SQLDATE BETWEEN @start_sql_date AND @end_sql_date
  AND (
    ActionGeo_FullName LIKE '%Strait of Hormuz%'
    OR ActionGeo_FullName LIKE '%Hormuz%'
    OR (
      ActionGeo_FullName LIKE '%Persian Gulf%'
      AND ActionGeo_CountryCode IN ('IRN', 'OMN', 'ARE')
    )
  )
  AND QuadClass IN (3, 4)
  AND NumSources >= 3
  AND SUBSTR(EventCode, 1, 2) IN ('17', '18', '19', '20')
ORDER BY SQLDATE ASC, NumMentions DESC
LIMIT 500;
