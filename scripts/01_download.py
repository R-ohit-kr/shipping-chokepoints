"""
Step 1: download the raw data. Never edit the files this script writes.

Sources
- IMF PortWatch Daily Chokepoints Data   -> data/raw/chokepoints_daily.csv   (all 28 chokepoints, 2019 to latest)
- IMF PortWatch chokepoints database     -> data/raw/chokepoints_meta.csv    (names, coordinates)
- IMF PortWatch ports database           -> data/raw/ports_meta.csv          (2,000+ ports, coordinates, size)
- IMF PortWatch Daily Ports Data         -> data/raw/ports_monthly/<year>_<month>.csv  (monthly sums, see below)
- FRED Brent crude, daily (DCOILBRENTEU) -> data/raw/brent_daily.csv
- World Bank country list                -> data/raw/wb_countries.csv        (region and income group)

Sources: UN Global Platform; IMF PortWatch (portwatch.imf.org).

The ports file has 6 million rows, so we do not take all of it. We keep:
- the 300 busiest ports (by PortWatch's vessel_count_total), plus every port in the
  countries this project writes about (Gulf, Red Sea, Suez and Panama countries);
- the two baseline years (2019 and 2022) and June 2023 to the latest date.
The project only uses monthly port totals, so we ask PortWatch to add up the days for us
(50 ports and one month per call). Asking for a whole year at once hits the server's time
limit, which it reports as "400 Invalid query parameters". This part takes about 30 to 60
minutes. It saves one file per month, so if it stops, run it again and it carries on.

Run from the project root:  python scripts/01_download.py
"""
import io
import json
import time
from pathlib import Path

import pandas as pd
import requests

RAW = Path("data/raw")
BASE = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/ArcGIS/rest/services"
CHOKEPOINTS_DAILY = f"{BASE}/Daily_Chokepoints_Data/FeatureServer/0/query"
CHOKEPOINTS_META = f"{BASE}/PortWatch_chokepoints_database/FeatureServer/0/query"
PORTS_META = f"{BASE}/PortWatch_ports_database/FeatureServer/0/query"
PORTS_DAILY = f"{BASE}/Daily_Ports_Data/FeatureServer/0/query"
FRED_BRENT = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILBRENTEU"
WB_COUNTRIES = "https://api.worldbank.org/v2/country?format=json&per_page=400"

TOP_N_PORTS = 300
# Countries the story is about: Gulf (Hormuz), Red Sea and Suez, Panama.
FOCUS_ISO3 = ["ARE", "BHR", "IRN", "IRQ", "KWT", "OMN", "QAT", "SAU",   # Gulf
              "DJI", "EGY", "ERI", "ISR", "JOR", "SDN", "YEM",          # Red Sea / Suez
              "PAN"]                                                     # Panama
PORT_YEARS = {2019: None, 2022: None, 2023: 6, 2024: None, 2025: None, 2026: None}   # 2023: from June
PORT_FIELDS = ["date", "portid", "portname", "country", "ISO3",
               "portcalls", "portcalls_tanker", "portcalls_container", "portcalls_dry_bulk",
               "portcalls_general_cargo", "portcalls_roro",
               "import", "import_tanker", "import_container", "import_dry_bulk",
               "import_general_cargo", "import_roro",
               "export", "export_tanker", "export_container", "export_dry_bulk",
               "export_general_cargo", "export_roro"]

PORT_KEYS = ["portid", "portname", "country", "ISO3", "year", "month"]
PORT_SUMS = [f for f in PORT_FIELDS if f not in ("date", "portid", "portname", "country", "ISO3")]

session = requests.Session()


def get_json(url, params, tries=10):
    """Query with retries, because the PortWatch server sometimes times out."""
    for attempt in range(1, tries + 1):
        try:
            r = session.post(url, data=params, timeout=120)     # POST: long queries do not fit in a URL
            r.raise_for_status()
            data = r.json()
            if "error" in data:
                raise RuntimeError(data["error"])
            return data
        except Exception as e:                      # noqa: BLE001 (we retry on anything)
            if attempt == tries:
                raise
            wait = min(60, 5 * 2 ** (attempt - 1))
            print(f"    retry {attempt} after error: {e} (waiting {wait}s)")
            time.sleep(wait)


def get_response(url, tries=6):
    """Plain GET with retries, for the FRED and World Bank files."""
    for attempt in range(1, tries + 1):
        try:
            r = session.get(url, timeout=120)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attempt == tries:
                raise
            print(f"    retry {attempt} after error: {e}")
            time.sleep(5 * attempt)


def port_month_sums(year, month, port_ids):
    """One row per port: the month's daily port calls and tonnes, added up by the server."""
    stats = [{"statisticType": "sum", "onStatisticField": f, "outStatisticFieldName": f"s_{f}"} for f in PORT_SUMS]
    stats.append({"statisticType": "count", "onStatisticField": "ObjectId", "outStatisticFieldName": "n_days"})
    rows = []
    for i in range(0, len(port_ids), 50):           # 50 ports at a time keeps each call fast
        ids = ",".join(f"'{p}'" for p in port_ids[i:i + 50])
        data = get_json(PORTS_DAILY, {"where": f"year = {year} AND month = {month} AND portid IN ({ids})",
                                      "outStatistics": json.dumps(stats),
                                      "groupByFieldsForStatistics": ",".join(PORT_KEYS), "f": "json"})
        if data.get("exceededTransferLimit"):
            raise RuntimeError(f"{year}-{month}: the server cut the result short")
        rows.extend(f["attributes"] for f in data["features"])
    df = pd.DataFrame(rows)
    return df.rename(columns={f"s_{f}": f for f in PORT_SUMS})


def page_query(url, where, out_fields="*", page_size=1000, order_by="ObjectId", label=""):
    """Page through an ArcGIS layer with resultOffset and return one DataFrame."""
    rows, offset = [], 0
    while True:
        data = get_json(url, {"where": where, "outFields": out_fields, "orderByFields": order_by,
                              "resultOffset": offset, "resultRecordCount": page_size,
                              "returnGeometry": "false", "f": "json"})
        feats = [f["attributes"] for f in data.get("features", [])]
        rows.extend(feats)
        offset += len(feats)
        if label and offset % (page_size * 20) == 0:
            print(f"    {label}: {offset:,} rows so far")
        if not feats or not data.get("exceededTransferLimit"):
            break
    return pd.DataFrame(rows)


def download_chokepoints():
    out = RAW / "chokepoints_daily.csv"
    print("1. Daily chokepoint transits (about 81,000 rows)...")
    df = page_query(CHOKEPOINTS_DAILY, "1=1", page_size=5000, label="chokepoints")
    df.to_csv(out, index=False)
    print(f"   saved {len(df):,} rows, {df['portid'].nunique()} chokepoints, "
          f"{df['date'].min()} to {df['date'].max()} -> {out}")

    print("2. Chokepoint list with coordinates...")
    try:
        meta = page_query(CHOKEPOINTS_META, "1=1")
        meta.to_csv(RAW / "chokepoints_meta.csv", index=False)
        print(f"   saved {len(meta)} chokepoints")
    except Exception as e:                          # noqa: BLE001
        print(f"   could not get it ({e}); 02_clean.py will use data/reference/chokepoints_reference.csv")


def download_ports():
    print("3. Port list with coordinates and size...")
    meta = page_query(PORTS_META, "1=1")
    meta.to_csv(RAW / "ports_meta.csv", index=False)
    print(f"   saved {len(meta):,} ports")

    top = meta.sort_values("vessel_count_total", ascending=False).head(TOP_N_PORTS)["portid"]
    focus = meta.loc[meta["ISO3"].isin(FOCUS_ISO3), "portid"]
    port_ids = sorted(set(top) | set(focus))
    (RAW / "ports_selected.txt").write_text("\n".join(port_ids))
    print(f"   picked {len(port_ids)} ports ({TOP_N_PORTS} busiest + {focus.nunique()} in focus countries)")

    folder = RAW / "ports_monthly"
    folder.mkdir(exist_ok=True)
    print("4. Monthly port calls and trade tonnes (the slow part)...")
    today = pd.Timestamp.today()
    for year, start in PORT_YEARS.items():
        for month in range(start or 1, 13):
            first = pd.Timestamp(year, month, 1)
            if first > today:
                break
            out = folder / f"{year}_{month:02d}.csv"
            # The last two months may still be filling up, so always fetch those again.
            if out.exists() and first < today - pd.DateOffset(months=2):
                continue
            df = port_month_sums(year, month, port_ids)
            if df.empty:
                print(f"   {year}-{month:02d}: no data yet")
                continue
            df.to_csv(out, index=False)
            print(f"   {year}-{month:02d}: saved {len(df):,} ports", flush=True)


def download_context():
    print("5. Brent crude price from FRED...")
    r = get_response(FRED_BRENT)
    brent = pd.read_csv(io.StringIO(r.text))
    brent.to_csv(RAW / "brent_daily.csv", index=False)
    print(f"   saved {len(brent):,} days")

    print("6. World Bank country list (region, income group)...")
    r = get_response(WB_COUNTRIES)
    rows = [{"country_iso3": c["id"], "country_name": c["name"],
             "region": c["region"]["value"], "income_group": c["incomeLevel"]["value"]}
            for c in r.json()[1] if c["region"]["value"] != "Aggregates"]
    pd.DataFrame(rows).to_csv(RAW / "wb_countries.csv", index=False)
    print(f"   saved {len(rows)} countries")


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    download_chokepoints()
    download_ports()
    download_context()
    (RAW / "download_log.json").write_text(json.dumps(
        {"downloaded_at_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
         "minutes": round((time.time() - t0) / 60, 1)}, indent=2))
    print(f"Done in {(time.time() - t0) / 60:.1f} minutes.")


if __name__ == "__main__":
    main()
