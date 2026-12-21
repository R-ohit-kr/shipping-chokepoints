-- Analysis views for the shipping chokepoints project (SQLite 3.28+ for window functions).
-- Each view answers part of one business question; 03_build_database.py saves every view as a CSV.

DROP VIEW IF EXISTS v_chokepoint_daily;
DROP VIEW IF EXISTS v_baseline;
DROP VIEW IF EXISTS v_pct_vs_baseline;
DROP VIEW IF EXISTS v_event_window;
DROP VIEW IF EXISTS v_rerouting;
DROP VIEW IF EXISTS v_port_loss_rank;
DROP VIEW IF EXISTS v_country_loss_rank;
DROP VIEW IF EXISTS v_recovery_days;
DROP VIEW IF EXISTS v_chokepoint_monthly;


-- 0. Daily transits per chokepoint and vessel type, plus an 'all' row that adds the five types.
--    Suspect zero days (data gaps) become NULL so they don't drag averages down.
CREATE VIEW v_chokepoint_daily AS
SELECT date_key, chokepoint_id, vessel_type,
       CASE WHEN is_suspect_zero = 1 THEN NULL ELSE transits END        AS transits,
       CASE WHEN is_suspect_zero = 1 THEN NULL ELSE capacity_tonnes END AS capacity_tonnes
FROM fact_chokepoint_daily
UNION ALL
SELECT date_key, chokepoint_id, 'all',
       CASE WHEN MAX(is_suspect_zero) = 1 THEN NULL ELSE SUM(transits) END,
       CASE WHEN MAX(is_suspect_zero) = 1 THEN NULL ELSE SUM(capacity_tonnes) END
FROM fact_chokepoint_daily
GROUP BY date_key, chokepoint_id;


-- 1. Baseline: the normal level for each chokepoint, vessel type and calendar day,
--    averaged over 2019 and 2022 (the years before the shocks; 2020 and 2021 left out for Covid).
CREATE VIEW v_baseline AS
SELECT f.chokepoint_id,
       f.vessel_type,
       d.month_day,
       AVG(f.transits)        AS baseline_transits,
       AVG(f.capacity_tonnes) AS baseline_capacity,
       COUNT(f.transits)      AS baseline_days
FROM v_chokepoint_daily f
JOIN dim_date d ON d.date_key = f.date_key
WHERE d.is_baseline_year = 1
GROUP BY f.chokepoint_id, f.vessel_type, d.month_day;


-- 2. Percent change against baseline (Q1). Both actual and baseline are smoothed with a
--    7 day centred average first, because single days are noisy (weekends, convoy days).
CREATE VIEW v_pct_vs_baseline AS
WITH j AS (
    SELECT f.date_key, d.date, d.year, f.chokepoint_id, f.vessel_type,
           f.transits, f.capacity_tonnes,
           b.baseline_transits, b.baseline_capacity
    FROM v_chokepoint_daily f
    JOIN dim_date d   ON d.date_key = f.date_key
    JOIN v_baseline b ON b.chokepoint_id = f.chokepoint_id
                     AND b.vessel_type   = f.vessel_type
                     AND b.month_day     = d.month_day
),
s AS (
    SELECT j.*,
           AVG(transits)          OVER w7  AS transits_7d,
           AVG(baseline_transits) OVER w7  AS baseline_7d,
           AVG(capacity_tonnes)   OVER w7  AS capacity_7d,
           AVG(baseline_capacity) OVER w7  AS baseline_capacity_7d,
           AVG(transits)          OVER w28 AS transits_28d,
           AVG(baseline_transits) OVER w28 AS baseline_28d
    FROM j
    WINDOW w7  AS (PARTITION BY chokepoint_id, vessel_type ORDER BY date_key
                   ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING),
           w28 AS (PARTITION BY chokepoint_id, vessel_type ORDER BY date_key
                   ROWS BETWEEN 27 PRECEDING AND CURRENT ROW)
)
SELECT date_key, date, year, chokepoint_id, vessel_type,
       transits, capacity_tonnes, baseline_transits, baseline_capacity,
       ROUND(transits_7d, 2)  AS transits_7d,
       ROUND(baseline_7d, 2)  AS baseline_7d,
       ROUND(100.0 * (transits_7d - baseline_7d) / NULLIF(baseline_7d, 0), 2)                 AS pct_vs_baseline_7d,
       ROUND(100.0 * (capacity_7d - baseline_capacity_7d) / NULLIF(baseline_capacity_7d, 0), 2) AS capacity_pct_vs_baseline_7d,
       ROUND(100.0 * (transits_28d - baseline_28d) / NULLIF(baseline_28d, 0), 2)              AS pct_vs_baseline_28d
FROM s;


-- 3. Event windows (Q1, Q3): every day from 60 days before to 180 days after each studied
--    event, for each chokepoint it hit or sent traffic to, tagged pre / during / post.
CREATE VIEW v_event_window AS
SELECT e.event_id, e.short_name AS event_short_name, b.chokepoint_id, b.role,
       p.vessel_type, p.date_key, p.date,
       CAST(julianday(p.date) - julianday(e.start_date) AS INTEGER) AS rel_day,
       CASE WHEN p.date <  e.start_date THEN 'pre'
            WHEN e.end_date IS NULL OR e.end_date = '' OR p.date <= e.end_date THEN 'during'
            ELSE 'post' END AS phase,
       p.transits, p.transits_7d, p.baseline_7d, p.pct_vs_baseline_7d, p.capacity_pct_vs_baseline_7d
FROM dim_event e
JOIN bridge_event_chokepoint b ON b.event_id = e.event_id
JOIN v_pct_vs_baseline p       ON p.chokepoint_id = b.chokepoint_id
WHERE e.study_anchor = 1
  AND julianday(p.date) BETWEEN julianday(e.start_date) - 60 AND julianday(e.start_date) + 180;


-- 4. Rerouting (Q2): from the Red Sea event start, Suez's daily shortfall against baseline next
--    to the Cape of Good Hope's daily surplus, with running totals. The simple SQL version;
--    04_analysis.py adds a difference-in-differences with control chokepoints.
CREATE VIEW v_rerouting AS
WITH ev AS (SELECT start_date FROM dim_event WHERE event_id = 'E2'),
suez AS (SELECT date, transits_7d, baseline_7d FROM v_pct_vs_baseline
         WHERE chokepoint_id = 'chokepoint1' AND vessel_type = 'all'),
cape AS (SELECT date, transits_7d, baseline_7d FROM v_pct_vs_baseline
         WHERE chokepoint_id = 'chokepoint7' AND vessel_type = 'all')
SELECT s.date,
       ROUND(s.baseline_7d - s.transits_7d, 2) AS suez_shortfall,
       ROUND(c.transits_7d - c.baseline_7d, 2) AS cape_surplus,
       ROUND(SUM(s.baseline_7d - s.transits_7d) OVER (ORDER BY s.date), 1) AS suez_shortfall_running,
       ROUND(SUM(c.transits_7d - c.baseline_7d) OVER (ORDER BY s.date), 1) AS cape_surplus_running
FROM suez s
JOIN cape c ON c.date = s.date
CROSS JOIN ev
WHERE s.date >= ev.start_date
  AND s.transits_7d IS NOT NULL AND c.transits_7d IS NOT NULL;


-- 5. Port loss ranking (Q4): each port's trade tonnes (imports + exports) in the event window
--    against the same calendar months of the baseline years, ranked within each event.
CREATE VIEW v_port_loss_rank AS
WITH port_month AS (
    SELECT month_key, port_id,
           SUM(import_tonnes + export_tonnes) AS trade_tonnes,
           SUM(port_calls)                    AS port_calls
    FROM fact_port_monthly
    GROUP BY month_key, port_id
),
base AS (
    SELECT p.port_id, m.month AS cal_month,
           AVG(p.trade_tonnes) AS base_tonnes,
           AVG(p.port_calls)   AS base_calls
    FROM port_month p
    JOIN dim_month m ON m.month_key = p.month_key
    WHERE m.year IN (2019, 2022)
    GROUP BY p.port_id, m.month
),
ev AS (
    SELECT event_id, short_name, port_window_start, port_window_end
    FROM dim_event WHERE study_anchor = 1
),
evp AS (
    SELECT e.event_id, e.short_name, p.port_id,
           COUNT(*)            AS n_months,
           SUM(p.trade_tonnes) AS event_tonnes,
           SUM(b.base_tonnes)  AS baseline_tonnes,
           SUM(p.port_calls)   AS event_calls,
           SUM(b.base_calls)   AS baseline_calls
    FROM ev e
    JOIN dim_month m  ON m.month_start BETWEEN e.port_window_start AND e.port_window_end
    JOIN port_month p ON p.month_key = m.month_key
    JOIN base b       ON b.port_id = p.port_id AND b.cal_month = m.month
    GROUP BY e.event_id, e.short_name, p.port_id
)
SELECT evp.event_id, evp.short_name AS event_short_name, evp.port_id,
       dp.port_name, dp.country_iso3, evp.n_months,
       ROUND(evp.event_tonnes)    AS event_tonnes,
       ROUND(evp.baseline_tonnes) AS baseline_tonnes,
       ROUND(evp.event_tonnes - evp.baseline_tonnes) AS change_tonnes,
       ROUND(100.0 * (evp.event_tonnes - evp.baseline_tonnes) / NULLIF(evp.baseline_tonnes, 0), 2) AS pct_change,
       RANK()         OVER (PARTITION BY evp.event_id ORDER BY evp.event_tonnes - evp.baseline_tonnes) AS loss_rank,
       ROUND(PERCENT_RANK() OVER (PARTITION BY evp.event_id
                                  ORDER BY (evp.event_tonnes - evp.baseline_tonnes) / NULLIF(evp.baseline_tonnes, 0)), 3)
                                                                                    AS pct_change_percentile
FROM evp
JOIN dim_port dp ON dp.port_id = evp.port_id
WHERE evp.baseline_tonnes > 0;


-- 6. Same ranking at country level (Q4).
CREATE VIEW v_country_loss_rank AS
WITH c AS (
    SELECT event_id, event_short_name, country_iso3,
           SUM(event_tonnes) AS event_tonnes, SUM(baseline_tonnes) AS baseline_tonnes,
           COUNT(*) AS n_ports
    FROM v_port_loss_rank
    GROUP BY event_id, event_short_name, country_iso3
)
SELECT c.event_id, c.event_short_name, c.country_iso3, dc.country_name, dc.region, c.n_ports,
       c.event_tonnes, c.baseline_tonnes,
       c.event_tonnes - c.baseline_tonnes AS change_tonnes,
       ROUND(100.0 * (c.event_tonnes - c.baseline_tonnes) / NULLIF(c.baseline_tonnes, 0), 2) AS pct_change,
       RANK() OVER (PARTITION BY c.event_id ORDER BY c.event_tonnes - c.baseline_tonnes) AS loss_rank
FROM c
LEFT JOIN dim_country dc ON dc.country_iso3 = c.country_iso3;


-- 7. Recovery days (Q5): the first day after the low point from which the 28 day average stays
--    within 10% of baseline for 28 days in a row. Two rules matter here:
--    - it must hold for 28 days, because a single day back over the line is noise (Suez did that
--      for two days in January 2024 on its way down);
--    - it must come after the worst day, because a shock can arrive in steps (Panama).
--    NULL recovery_date = no lasting recovery by the last day in the data.
CREATE VIEW v_recovery_days AS
WITH ev AS (
    SELECT e.event_id, e.short_name, e.start_date, b.chokepoint_id
    FROM dim_event e
    JOIN bridge_event_chokepoint b ON b.event_id = e.event_id AND b.role = 'hit'
    WHERE e.study_anchor = 1
),
d AS (
    SELECT ev.event_id, ev.chokepoint_id, p.date, p.pct_vs_baseline_28d AS pct,
           MIN(p.pct_vs_baseline_28d) OVER w_next AS min_next_28,
           COUNT(*)                   OVER w_next AS n_next,
           ROW_NUMBER() OVER (PARTITION BY ev.event_id, ev.chokepoint_id ORDER BY p.pct_vs_baseline_28d, p.date) AS low_rank,
           ROW_NUMBER() OVER (PARTITION BY ev.event_id, ev.chokepoint_id ORDER BY p.date DESC) AS last_rank
    FROM ev
    JOIN v_pct_vs_baseline p ON p.chokepoint_id = ev.chokepoint_id AND p.vessel_type = 'all'
    WHERE p.date >= ev.start_date
    WINDOW w_next AS (PARTITION BY ev.event_id, ev.chokepoint_id ORDER BY p.date
                      ROWS BETWEEN CURRENT ROW AND 27 FOLLOWING)
),
low  AS (SELECT event_id, chokepoint_id, date AS worst_date, pct AS worst_pct_28d FROM d WHERE low_rank = 1),
last AS (SELECT event_id, chokepoint_id, date AS last_date, pct AS latest_pct_28d FROM d WHERE last_rank = 1),
rec  AS (
    SELECT d.event_id, d.chokepoint_id, MIN(d.date) AS recovery_date
    FROM d JOIN low ON low.event_id = d.event_id AND low.chokepoint_id = d.chokepoint_id
    WHERE d.date > low.worst_date AND d.n_next = 28 AND d.min_next_28 >= -10
    GROUP BY d.event_id, d.chokepoint_id
)
SELECT ev.event_id, ev.short_name AS event_short_name, ev.chokepoint_id, c.chokepoint_name, ev.start_date,
       low.worst_pct_28d, low.worst_date, rec.recovery_date,
       CAST(julianday(rec.recovery_date) - julianday(ev.start_date) AS INTEGER) AS recovery_days,
       last.latest_pct_28d, last.last_date,
       CASE WHEN low.worst_pct_28d >= -10 THEN 'never fell 10% below baseline'
            WHEN rec.recovery_date IS NULL THEN 'not recovered by ' || last.last_date
            WHEN last.latest_pct_28d < -10 THEN 'recovered, but below again now'
            ELSE 'recovered' END AS status
FROM ev
JOIN low  ON low.event_id  = ev.event_id AND low.chokepoint_id  = ev.chokepoint_id
JOIN last ON last.event_id = ev.event_id AND last.chokepoint_id = ev.chokepoint_id
LEFT JOIN rec ON rec.event_id = ev.event_id AND rec.chokepoint_id = ev.chokepoint_id
JOIN dim_chokepoint c ON c.chokepoint_id = ev.chokepoint_id;


-- 8. Monthly totals per chokepoint and vessel type, a light table for Power BI line charts.
CREATE VIEW v_chokepoint_monthly AS
SELECT d.month_key, f.chokepoint_id, f.vessel_type,
       SUM(f.transits)        AS transits,
       SUM(f.capacity_tonnes) AS capacity_tonnes,
       COUNT(f.transits)      AS days_with_data
FROM v_chokepoint_daily f
JOIN dim_date d ON d.date_key = f.date_key
GROUP BY d.month_key, f.chokepoint_id, f.vessel_type;
