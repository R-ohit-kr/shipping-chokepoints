"""
Step 3: load the clean CSVs into a SQLite database and create the SQL views.

Output: data/shipping.db  (open it in DB Browser for SQLite or DBeaver, or connect Power BI
        with the SQLite ODBC driver)
        outputs/sql_results/*.csv  (each view saved as a CSV, handy for Power BI)

Run from the project root:  python scripts/03_build_database.py
"""
import sqlite3
import time
from pathlib import Path

import pandas as pd

DB_FILE = Path("data/shipping.db")
CLEAN = Path("data/clean")
SQL = Path("sql")
RESULTS = Path("outputs/sql_results")

TABLES = ["dim_date", "dim_month", "dim_chokepoint", "dim_country", "dim_port", "dim_event",
          "bridge_event_chokepoint", "fact_chokepoint_daily", "fact_port_monthly", "ref_brent_daily"]
# v_pct_vs_baseline has a row per chokepoint, day and vessel type (about 490,000 rows), so only
# the all-vessel rows are saved as CSV. The full view stays in the database.
VIEWS = {"v_baseline": None,
         "v_pct_vs_baseline": "vessel_type = 'all'",
         "v_event_window": None,
         "v_rerouting": None,
         "v_port_loss_rank": None,
         "v_country_loss_rank": None,
         "v_recovery_days": None,
         "v_chokepoint_monthly": None}
PREVIEW_OVER, PREVIEW_ROWS = 400_000, 100   # bytes, rows


def readable_recovery(df):
    """For the CSV only: a route with no lasting recovery has no recovery date, so say so in the
    empty cells instead of leaving them blank. The view itself keeps NULLs, which the analysis
    and Power BI read as numbers and dates."""
    df = df.copy()
    gone = df["recovery_date"].isna()
    df["recovery_days"] = df["recovery_days"].astype("Int64").astype(object)
    df.loc[gone, ["recovery_date", "recovery_days"]] = "not recovered"
    return df


def main():
    DB_FILE.unlink(missing_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_FILE)

    # 1. Create empty tables from our own DDL (so types and keys are ours, not pandas' guesses)
    con.executescript((SQL / "01_create_tables.sql").read_text(encoding="utf-8"))

    # 2. Load each clean CSV into its table
    for t in TABLES:
        df = pd.read_csv(CLEAN / f"{t}.csv")
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
        df = df[[c for c in cols if c in df.columns]]
        df = df.astype(object).where(df.notna(), None)
        con.executemany(f"INSERT INTO {t} ({', '.join(df.columns)}) VALUES ({', '.join('?' * len(df.columns))})",
                        df.itertuples(index=False, name=None))
        print(f"  loaded {t:<26} {len(df):>9,} rows")
    con.commit()

    # 3. Views
    con.executescript((SQL / "02_views.sql").read_text(encoding="utf-8"))

    # 4. Save each view as CSV and print a quick sanity line
    for v, where in VIEWS.items():
        t0 = time.time()
        q = f"SELECT * FROM {v}" + (f" WHERE {where}" if where else "")
        df = pd.read_sql(q, con)
        if v == "v_recovery_days":
            df = readable_recovery(df)
        df.to_csv(RESULTS / f"{v}.csv", index=False)
        # GitHub only shows a CSV as a table under about 512 KB, so big views also get a
        # 100-row preview that it can display.
        if (RESULTS / f"{v}.csv").stat().st_size > PREVIEW_OVER:
            (RESULTS / "preview").mkdir(exist_ok=True)
            df.head(PREVIEW_ROWS).to_csv(RESULTS / "preview" / f"{v}_preview.csv", index=False)
        print(f"  view  {v:<26} {len(df):>9,} rows  ({time.time() - t0:.1f}s)")

    # 5. Test cell: no baseline should be zero or missing for a busy chokepoint
    zero = con.execute("""SELECT COUNT(*) FROM v_baseline
                          WHERE vessel_type = 'all' AND (baseline_transits IS NULL OR baseline_transits = 0)
                            AND chokepoint_id IN ('chokepoint1','chokepoint2','chokepoint4','chokepoint6','chokepoint7')""").fetchone()[0]
    assert zero == 0, f"{zero} zero or missing baseline days at the studied chokepoints"
    con.close()
    print(f"Database ready: {DB_FILE}")


if __name__ == "__main__":
    main()
