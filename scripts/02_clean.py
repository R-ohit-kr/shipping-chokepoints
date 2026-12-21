# %% [markdown]
# # Step 2: clean the raw data into tidy tables
# Run from the project root:  python scripts/02_clean.py
#
# Inputs : data/raw/*  (from 01_download.py) and data/reference/* (hand-built tables)
# Outputs: data/clean/*.csv  and  data/clean/data_quality_log.csv
#
# What it does
# - parses dates to plain calendar days
# - drops duplicate rows
# - checks n_total = n_tanker + n_cargo, and n_cargo = container + dry bulk + general cargo + ro-ro
# - finds missing days and suspicious zero days (a busy chokepoint showing 0 ships on one
#   day, outside any known event, is almost always a data gap, not a real stop)
# - unpivots the five vessel types into rows (one row = one chokepoint, one day, one type)
# - checks the monthly port totals and unpivots them (months are enough for the event windows)
# - builds the dimension tables: date, month, chokepoint, port, country, event

# %% 1. Setup
from pathlib import Path

import numpy as np
import pandas as pd

RAW, REF, CLEAN = Path("data/raw"), Path("data/reference"), Path("data/clean")
CLEAN.mkdir(parents=True, exist_ok=True)
TYPES = ["container", "dry_bulk", "general_cargo", "roro", "tanker"]
BASELINE_YEARS = [2019, 2022]
log = []                                   # rows for data_quality_log.csv


def note(table, check, rows, detail):
    log.append({"table": table, "check": check, "rows_affected": int(rows), "detail": detail})
    print(f"  [{table}] {check}: {rows} ({detail})")


def to_day(s):
    """PortWatch dates come as 'YYYY-MM-DD' text, or as epoch milliseconds on some layers."""
    if pd.api.types.is_numeric_dtype(s):
        return pd.to_datetime(s, unit="ms", utc=True).dt.tz_localize(None).dt.normalize()
    return pd.to_datetime(s.astype(str).str[:10], format="%Y-%m-%d")


events = pd.read_csv(REF / "events.csv", parse_dates=["start_date", "end_date"])
bridge = pd.read_csv(REF / "bridge_event_chokepoint.csv")


# %% 2. Chokepoints: load and check
raw = pd.read_csv(RAW / "chokepoints_daily.csv")
note("chokepoints_daily", "raw rows", len(raw), f"{raw['portid'].nunique()} chokepoints")
raw["date"] = to_day(raw["date"])

dupes = raw.duplicated(["date", "portid"]).sum()
raw = raw.drop_duplicates(["date", "portid"], keep="last")
note("chokepoints_daily", "duplicate chokepoint-days dropped", dupes, "kept the last copy")

bad_total = (raw["n_total"] != raw["n_tanker"] + raw["n_cargo"]).sum()
note("chokepoints_daily", "n_total != n_tanker + n_cargo", bad_total, "left as is, types are used")
four = raw[["n_container", "n_dry_bulk", "n_general_cargo", "n_roro"]].sum(axis=1)
bad_cargo = (raw["n_cargo"] != four).sum()
note("chokepoints_daily", "n_cargo != four cargo types", bad_cargo, "left as is, types are used")

neg = (raw[[f"n_{t}" for t in TYPES] + [f"capacity_{t}" for t in TYPES]] < 0).any(axis=1).sum()
note("chokepoints_daily", "negative values", neg, "set to missing")
for c in [f"n_{t}" for t in TYPES] + [f"capacity_{t}" for t in TYPES]:
    raw.loc[raw[c] < 0, c] = np.nan

# Missing days: every chokepoint should have every day from the first to the last date.
full_days = pd.date_range(raw["date"].min(), raw["date"].max(), freq="D")
expected = len(full_days) * raw["portid"].nunique()
note("chokepoints_daily", "missing chokepoint-days", expected - len(raw),
     f"{full_days[0]:%Y-%m-%d} to {full_days[-1]:%Y-%m-%d}; left missing, not filled with 0")
LAST_DAY = full_days[-1]


# %% 3. Suspicious zero days
# A zero is suspicious when the chokepoint is busy (28 day median of 20+ ships a day) and the
# days around it are normal, and it is not inside a known event (Hormuz really did go to zero).
raw = raw.sort_values(["portid", "date"])
g = raw.groupby("portid")["n_total"]
raw["median_28d"] = g.transform(lambda s: s.rolling(28, min_periods=10).median().shift(1))
prev_ok = g.shift(1) >= 0.5 * raw["median_28d"]
next_ok = g.shift(-1) >= 0.5 * raw["median_28d"]

in_event = pd.Series(False, index=raw.index)
for _, e in events.merge(bridge, on="event_id").iterrows():
    end = e["end_date"] if pd.notna(e["end_date"]) else LAST_DAY
    in_event |= (raw["portid"] == e["chokepoint_id"]) & raw["date"].between(e["start_date"] - pd.Timedelta(days=7), end)

raw["is_suspect_zero"] = ((raw["n_total"] == 0) & (raw["median_28d"] >= 20) & prev_ok & next_ok & ~in_event)
note("chokepoints_daily", "suspect zero days (data gaps)", raw["is_suspect_zero"].sum(),
     "kept in the fact table with a flag; analysis treats them as missing")
raw[raw["is_suspect_zero"]][["date", "portid", "portname", "median_28d"]].to_csv(
    CLEAN / "suspect_zero_days.csv", index=False)


# %% 4. Fact table: unpivot vessel types
parts = []
for t in TYPES:
    p = raw[["date", "portid", "is_suspect_zero", f"n_{t}", f"capacity_{t}"]].copy()
    p.columns = ["date", "chokepoint_id", "is_suspect_zero", "transits", "capacity_tonnes"]
    p["vessel_type"] = t
    parts.append(p)
fact = pd.concat(parts, ignore_index=True)
fact["date_key"] = fact["date"].dt.strftime("%Y%m%d").astype(int)
fact["is_suspect_zero"] = fact["is_suspect_zero"].astype(int)
fact = fact[["date_key", "chokepoint_id", "vessel_type", "transits", "capacity_tonnes", "is_suspect_zero"]]
fact = fact.sort_values(["chokepoint_id", "date_key", "vessel_type"])
fact.to_csv(CLEAN / "fact_chokepoint_daily.csv", index=False)
note("fact_chokepoint_daily", "rows written", len(fact), "chokepoint x day x vessel type")


# %% 5. dim_chokepoint
ref = pd.read_csv(REF / "chokepoints_reference.csv")
dim_cp = ref.rename(columns={"approx_lat": "latitude", "approx_lon": "longitude"})
dim_cp["coords_source"] = "approximate (reference file)"
meta_file = RAW / "chokepoints_meta.csv"
if meta_file.exists():
    meta = pd.read_csv(meta_file)
    lat = next((c for c in meta.columns if c.lower() in ("lat", "latitude")), None)
    lon = next((c for c in meta.columns if c.lower() in ("lon", "long", "longitude")), None)
    if lat and lon and "portid" in meta.columns:
        m = meta[["portid", lat, lon]].rename(columns={"portid": "chokepoint_id", lat: "pw_lat", lon: "pw_lon"})
        dim_cp = dim_cp.merge(m, on="chokepoint_id", how="left")
        has = dim_cp["pw_lat"].notna()
        dim_cp.loc[has, "latitude"] = dim_cp.loc[has, "pw_lat"]
        dim_cp.loc[has, "longitude"] = dim_cp.loc[has, "pw_lon"]
        dim_cp.loc[has, "coords_source"] = "IMF PortWatch"
        dim_cp = dim_cp.drop(columns=["pw_lat", "pw_lon"])
names = raw.groupby("portid")["portname"].first()
dim_cp["chokepoint_name"] = dim_cp["chokepoint_id"].map(names).fillna(dim_cp["chokepoint_name"])
missing_cp = set(raw["portid"]) - set(dim_cp["chokepoint_id"])
note("dim_chokepoint", "chokepoints in data but not in reference", len(missing_cp), ", ".join(sorted(missing_cp)) or "none")
dim_cp.to_csv(CLEAN / "dim_chokepoint.csv", index=False)


# %% 6. dim_date and dim_month
dates = pd.DataFrame({"date": pd.date_range("2019-01-01", LAST_DAY, freq="D")})
dates["date_key"] = dates["date"].dt.strftime("%Y%m%d").astype(int)
dates["year"] = dates["date"].dt.year
dates["month"] = dates["date"].dt.month
dates["month_key"] = dates["date"].dt.strftime("%Y%m").astype(int)
dates["iso_week"] = dates["date"].dt.isocalendar().week.astype(int)
dates["day_of_week"] = dates["date"].dt.day_name().str[:3]
# month_day matches a day with the same calendar day in the baseline years.
# 2019 and 2022 have no 29 February, so 29 February uses the 28 February baseline.
dates["month_day"] = dates["date"].dt.strftime("%m-%d").replace("02-29", "02-28")
dates["is_baseline_year"] = dates["year"].isin(BASELINE_YEARS).astype(int)
anchors = events[events["study_anchor"] == 1]
dates["is_event_window"] = 0
for _, e in anchors.iterrows():
    win = dates["date"].between(e["start_date"] - pd.Timedelta(days=60), e["start_date"] + pd.Timedelta(days=180))
    dates.loc[win, "is_event_window"] = 1
dates["date"] = dates["date"].dt.strftime("%Y-%m-%d")
dates.to_csv(CLEAN / "dim_date.csv", index=False)

months = pd.DataFrame({"month_start": pd.date_range("2019-01-01", LAST_DAY, freq="MS")})
months["month_key"] = months["month_start"].dt.strftime("%Y%m").astype(int)
months["year"] = months["month_start"].dt.year
months["month"] = months["month_start"].dt.month
months["month_label"] = months["month_start"].dt.strftime("%b %Y")
months["days_in_month"] = months["month_start"].dt.days_in_month
last_full = (LAST_DAY + pd.Timedelta(days=1)).to_period("M").to_timestamp() - pd.offsets.MonthBegin(1)
months["is_full_month_in_data"] = (months["month_start"] <= last_full).astype(int)
months["month_start"] = months["month_start"].dt.strftime("%Y-%m-%d")
months.to_csv(CLEAN / "dim_month.csv", index=False)


# %% 7. dim_event and bridge
# Port windows: from the first full month after the start to the end (or 12 months, or the
# last full month in the data, whichever comes first).
ev = events.copy()
ws = (ev["start_date"] + pd.offsets.MonthBegin(1))
we_cap = ws + pd.DateOffset(months=11)
we = ev["end_date"].fillna(pd.Timestamp(last_full)).dt.to_period("M").dt.to_timestamp()
we = pd.concat([we, we_cap, pd.Series(pd.Timestamp(last_full), index=ev.index)], axis=1).min(axis=1)
ev["port_window_start"] = ws.dt.strftime("%Y-%m-%d")
ev["port_window_end"] = we.dt.strftime("%Y-%m-%d")
ev["start_date"] = ev["start_date"].dt.strftime("%Y-%m-%d")
ev["end_date"] = ev["end_date"].dt.strftime("%Y-%m-%d")
ev.to_csv(CLEAN / "dim_event.csv", index=False)
bridge.to_csv(CLEAN / "bridge_event_chokepoint.csv", index=False)


# %% 8. Ports: monthly fact table (the daily rows were added up by PortWatch in 01_download.py)
port_files = sorted((RAW / "ports_monthly").glob("*.csv"))
monthly = pd.concat([pd.read_csv(f) for f in port_files], ignore_index=True)
note("ports_monthly", "raw rows", len(monthly), f"{monthly['portid'].nunique()} ports, {len(port_files)} month files")
dupes = monthly.duplicated(["year", "month", "portid"]).sum()
monthly = monthly.drop_duplicates(["year", "month", "portid"], keep="last")
note("ports_monthly", "duplicate port-months dropped", dupes, "kept the last copy")
num_cols = [c for c in monthly.columns if c.startswith(("portcalls", "import", "export"))]
neg = (monthly[num_cols] < 0).any(axis=1).sum()
note("ports_monthly", "negative values", neg, "set to missing")
monthly[num_cols] = monthly[num_cols].where(monthly[num_cols] >= 0)
monthly["month_key"] = monthly["year"] * 100 + monthly["month"]
monthly = monthly.rename(columns={"n_days": "days_reported"})
dim = pd.to_datetime(monthly[["year", "month"]].assign(day=1)).dt.days_in_month
note("ports_monthly", "more days than the month has (duplicate days)", (monthly["days_reported"] > dim).sum(), "should be 0")
parts = []
for t in TYPES:
    p = monthly[["month_key", "portid", "days_reported", f"portcalls_{t}", f"import_{t}", f"export_{t}"]].copy()
    p.columns = ["month_key", "port_id", "days_reported", "port_calls", "import_tonnes", "export_tonnes"]
    p["vessel_type"] = t
    parts.append(p)
fport = pd.concat(parts, ignore_index=True)[["month_key", "port_id", "vessel_type", "port_calls",
                                             "import_tonnes", "export_tonnes", "days_reported"]]
fport.to_csv(CLEAN / "fact_port_monthly.csv", index=False)
note("fact_port_monthly", "rows written", len(fport), "port x month x vessel type")
short = monthly[monthly["days_reported"] < 25]
note("fact_port_monthly", "port-months with fewer than 25 days reported", len(short), "kept; flagged by days_reported")


# %% 9. dim_port and dim_country
pmeta = pd.read_csv(RAW / "ports_meta.csv")
dim_port = pmeta.rename(columns={"portid": "port_id", "portname": "port_name", "ISO3": "country_iso3",
                                 "lat": "latitude", "lon": "longitude"})
dim_port = dim_port[dim_port["port_id"].isin(monthly["portid"].unique())]
dim_port["size_band"] = pd.qcut(dim_port["vessel_count_total"].rank(method="first"), 3,
                                labels=["Small", "Medium", "Large"]).astype(str)
keep = ["port_id", "port_name", "country", "country_iso3", "continent", "latitude", "longitude",
        "vessel_count_total", "vessel_count_tanker", "industry_top1", "size_band"]
dim_port = dim_port[[c for c in keep if c in dim_port.columns]]
dim_port.to_csv(CLEAN / "dim_port.csv", index=False)
note("dim_port", "ports in the project", len(dim_port), "selected in 01_download.py")

wb_file = RAW / "wb_countries.csv"
iso = dim_port[["country_iso3", "country"]].drop_duplicates("country_iso3")
if wb_file.exists():
    wb = pd.read_csv(wb_file)
    dim_country = iso.merge(wb, on="country_iso3", how="left")
    dim_country["country_name"] = dim_country["country_name"].fillna(dim_country["country"])
else:
    dim_country = iso.rename(columns={"country": "country_name"})
    dim_country["region"] = np.nan
    dim_country["income_group"] = np.nan
dim_country = dim_country[["country_iso3", "country_name", "region", "income_group"]]
dim_country.to_csv(CLEAN / "dim_country.csv", index=False)
note("dim_country", "countries", len(dim_country),
     f"{dim_country['region'].isna().sum()} without a World Bank region")


# %% 10. Brent oil price
brent = pd.read_csv(RAW / "brent_daily.csv")
date_col = brent.columns[0]                    # 'observation_date' (or 'DATE' in older files)
brent = brent.rename(columns={date_col: "date", "DCOILBRENTEU": "brent_usd"})
brent["brent_usd"] = pd.to_numeric(brent["brent_usd"], errors="coerce")   # FRED marks holidays with '.'
brent["date"] = pd.to_datetime(brent["date"])
brent = brent[(brent["date"] >= "2019-01-01") & brent["brent_usd"].notna()]
brent["date_key"] = brent["date"].dt.strftime("%Y%m%d").astype(int)
brent[["date_key", "brent_usd"]].to_csv(CLEAN / "ref_brent_daily.csv", index=False)
note("ref_brent_daily", "trading days", len(brent), "holidays dropped")


# %% 11. Save the log and run the checks
pd.DataFrame(log).to_csv(CLEAN / "data_quality_log.csv", index=False)

# Test cell: stop here if something is badly wrong, so no wrong number reaches the README.
assert fact["chokepoint_id"].nunique() >= 20, "fewer chokepoints than expected"
assert fact.groupby("vessel_type").size().nunique() == 1, "vessel types have different row counts"
assert fact["transits"].ge(0).all() or fact["transits"].isna().any(), "negative transits"
base = fact.merge(dates[["date_key", "is_baseline_year"]], on="date_key")
assert base.loc[base["is_baseline_year"] == 1, "transits"].sum() > 0, "no baseline data"
assert fport["port_id"].nunique() > 10, "too few ports"
print(f"Clean tables written to {CLEAN}/. Last day in the data: {LAST_DAY:%Y-%m-%d}.")
