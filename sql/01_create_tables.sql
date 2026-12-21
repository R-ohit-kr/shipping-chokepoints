-- Star schema for the shipping chokepoints project (SQLite).
-- Two fact tables (chokepoint days, port months), shared dimensions, one context table.

DROP TABLE IF EXISTS fact_chokepoint_daily;
DROP TABLE IF EXISTS fact_port_monthly;
DROP TABLE IF EXISTS dim_date;
DROP TABLE IF EXISTS dim_month;
DROP TABLE IF EXISTS dim_chokepoint;
DROP TABLE IF EXISTS dim_port;
DROP TABLE IF EXISTS dim_country;
DROP TABLE IF EXISTS dim_event;
DROP TABLE IF EXISTS bridge_event_chokepoint;
DROP TABLE IF EXISTS ref_brent_daily;

CREATE TABLE dim_date (
    date_key          INTEGER PRIMARY KEY,   -- 20240115
    date              TEXT NOT NULL,         -- '2024-01-15'
    year              INTEGER,
    month             INTEGER,
    month_key         INTEGER,               -- 202401
    iso_week          INTEGER,
    day_of_week       TEXT,
    month_day         TEXT,                  -- '01-15', used to match the baseline years
    is_baseline_year  INTEGER,               -- 1 for 2019 and 2022
    is_event_window   INTEGER                -- 1 if within -60/+180 days of a studied event
);

CREATE TABLE dim_month (
    month_key              INTEGER PRIMARY KEY,
    month_start            TEXT NOT NULL,
    year                   INTEGER,
    month                  INTEGER,
    month_label            TEXT,
    days_in_month          INTEGER,
    is_full_month_in_data  INTEGER
);

CREATE TABLE dim_chokepoint (
    chokepoint_id      TEXT PRIMARY KEY,
    chokepoint_name    TEXT NOT NULL,
    region             TEXT,
    sea                TEXT,
    latitude           REAL,
    longitude          REAL,
    alternative_route  TEXT,
    coords_source      TEXT
);

CREATE TABLE dim_country (
    country_iso3   TEXT PRIMARY KEY,
    country_name   TEXT,
    region         TEXT,
    income_group   TEXT
);

CREATE TABLE dim_port (
    port_id             TEXT PRIMARY KEY,
    port_name           TEXT,
    country             TEXT,
    country_iso3        TEXT REFERENCES dim_country(country_iso3),
    continent           TEXT,
    latitude            REAL,
    longitude           REAL,
    vessel_count_total  INTEGER,
    vessel_count_tanker REAL,
    industry_top1       TEXT,
    size_band           TEXT
);

CREATE TABLE dim_event (
    event_id           TEXT PRIMARY KEY,
    event_name         TEXT NOT NULL,
    event_type         TEXT,                 -- conflict, drought, blockage, recovery
    start_date         TEXT NOT NULL,
    end_date           TEXT,                 -- empty = still going on
    study_anchor       INTEGER,              -- 1 = one of the three events studied in depth
    short_name         TEXT,
    date_checked       TEXT,
    source_name        TEXT,
    source_url         TEXT,
    notes              TEXT,
    port_window_start  TEXT,                 -- first month used for port impact
    port_window_end    TEXT                  -- last month used for port impact
);

CREATE TABLE bridge_event_chokepoint (
    event_id       TEXT REFERENCES dim_event(event_id),
    chokepoint_id  TEXT REFERENCES dim_chokepoint(chokepoint_id),
    role           TEXT,                     -- hit or detour
    PRIMARY KEY (event_id, chokepoint_id)
);

CREATE TABLE fact_chokepoint_daily (
    date_key         INTEGER REFERENCES dim_date(date_key),
    chokepoint_id    TEXT REFERENCES dim_chokepoint(chokepoint_id),
    vessel_type      TEXT,                   -- container, dry_bulk, general_cargo, roro, tanker
    transits         INTEGER,
    capacity_tonnes  INTEGER,                -- estimated cargo capacity, metric tonnes
    is_suspect_zero  INTEGER,                -- 1 = zero day that looks like a data gap
    PRIMARY KEY (date_key, chokepoint_id, vessel_type)
);

CREATE TABLE fact_port_monthly (
    month_key      INTEGER REFERENCES dim_month(month_key),
    port_id        TEXT REFERENCES dim_port(port_id),
    vessel_type    TEXT,
    port_calls     INTEGER,
    import_tonnes  REAL,
    export_tonnes  REAL,
    days_reported  INTEGER,
    PRIMARY KEY (month_key, port_id, vessel_type)
);

CREATE TABLE ref_brent_daily (
    date_key   INTEGER PRIMARY KEY,
    brent_usd  REAL
);

CREATE INDEX ix_fcd_cp_date ON fact_chokepoint_daily (chokepoint_id, date_key);
CREATE INDEX ix_fpm_port    ON fact_port_monthly (port_id, month_key);
CREATE INDEX ix_date_md     ON dim_date (month_day);
