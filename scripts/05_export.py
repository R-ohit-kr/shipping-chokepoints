# %% [markdown]
# # Export: summary table, Power BI tables, and the README findings
# Run from the project root:  python scripts/05_export.py   (after 04_analysis.py)
#
# 1. outputs/summary.csv     one headline row per business question
# 2. dashboard/data/*.csv    the tables Power BI loads (dimensions, facts, analysis results)
# 3. README.md               replaces the text between the FINDINGS markers with real numbers

# %% 1. Setup
import json
import shutil
import sqlite3
from pathlib import Path

import pandas as pd

OUT = Path("outputs")
PBI = Path("dashboard/data")
PBI.mkdir(parents=True, exist_ok=True)
H = json.loads((OUT / "headlines.json").read_text(encoding="utf-8"))
findings_md = (OUT / "findings.md").read_text(encoding="utf-8")
con = sqlite3.connect("data/shipping.db")


def pct(x):
    try:
        return f"{float(x):+.0f}%"
    except (TypeError, ValueError):
        return "n/a"


# %% 2. Summary table: one headline per question
impact = pd.read_csv(OUT / "event_impact.csv")
timing = pd.read_csv(OUT / "vessel_type_timing.csv")
did = pd.read_csv(OUT / "rerouting_did.csv").iloc[0]
rec = pd.read_csv(OUT / "recovery_days.csv")
gap = pd.read_csv(OUT / "forecast_gap.csv")
anom = pd.read_csv(OUT / "anomaly_eval.csv")
country = pd.read_csv(OUT / "country_impact.csv")

rows = []
q1 = ("Worst 28 days in the first year: "
      + "; ".join(f"{r.chokepoint} {pct(r.worst_pct_28d)}" for r in impact.itertuples()))
rows.append(("Q1", "How hard did each shock hit traffic?", q1, "event_impact.csv"))
rows.append(("Q2", "How much Suez traffic moved to the Cape, and what did it cost?",
             f"About {did.rerouted_ships_per_day:.0f} ships a day ({did.rerouted_ships_total:,.0f} in {did.post_window[:4]}), "
             f"{did.extra_ship_days:,.0f} extra ship-days at {did.detour_extra_days_assumed:.0f} days each",
             "rerouting_did.csv"))
first = (timing.dropna(subset=["left_rel_day"]).query("baseline_ships_per_day >= 1")
         .sort_values("left_rel_day").groupby(["event", "chokepoint"]).head(1))
q3 = "; ".join(f"{r.event} at {r.chokepoint}: {r.vessel_type.replace('_', ' ')} left first" for r in first.itertuples())
rows.append(("Q3", "Which ship types left first?", q3, "vessel_type_timing.csv"))
shared = {e: v["same_pattern_as"] for e, v in H["country_impact"].items()}
losers = country[~country["event_short_name"].isin([e for e, o in shared.items() if o])]
losers = losers.sort_values("change_tonnes").groupby("event_short_name").head(3)
q4 = "; ".join(f"{r.event_short_name}: {r.country_name} {r.change_tonnes / 1e6:,.1f} million t ({pct(r.pct_change)})"
               for r in losers.itertuples())
unclear = [e for e, o in shared.items() if o]
if unclear:
    q4 += f". {' and '.join(unclear)}: no clear country effect (countries moved the same way in both windows)"
rows.append(("Q4", "Which countries and ports lost the most trade?", q4, "country_impact.csv, port_impact.csv"))
q5 = "; ".join(f"{r.chokepoint_name}: " + (f"{int(r.recovery_days)} days ({r.status})" if pd.notna(r.recovery_days) else r.status)
               for r in rec.itertuples())
rows.append(("Q5", "How long did recovery take?", q5, "recovery_days.csv"))
q6 = "; ".join(f"{r.chokepoint}: {r.gap_ships:,} fewer ships ({pct(r.gap_pct)}) over {r.days} days" for r in gap.itertuples())
rows.append(("Q6", "How many ships went missing against a no-shock forecast?", q6, "forecast_gap.csv"))
q7 = "; ".join(f"{r.chokepoint}: " + (f"level alert on day {int(r.level_alert_days_after_start):+d}"
                                      if pd.notna(r.level_alert_days_after_start) else "no level alert")
               for r in anom.itertuples())
q7 += (f"; false alarms per chokepoint per year: {H['anomaly']['false_level_alerts_per_chokepoint_year']} (level rule), "
       f"{H['anomaly']['false_flags_per_chokepoint_year']} (STL flag)")
rows.append(("Q7", "Could a simple alert have caught it early?", q7, "anomaly_eval.csv"))
summary = pd.DataFrame(rows, columns=["question", "business_question", "headline", "detail_file"])
summary.to_csv(OUT / "summary.csv", index=False)
print(summary.to_string(index=False))


# %% 3. Power BI tables
# Dimensions and facts straight from the database, plus the analysis outputs.
for table in ["dim_date", "dim_month", "dim_chokepoint", "dim_country", "dim_port", "dim_event",
              "bridge_event_chokepoint", "ref_brent_daily"]:
    pd.read_sql(f"SELECT * FROM {table}", con).to_csv(PBI / f"{table}.csv", index=False)
# Daily chokepoint fact with the baseline joined on, so DAX stays simple
pd.read_sql("""SELECT date_key, chokepoint_id, vessel_type, transits, capacity_tonnes,
                      baseline_transits, baseline_capacity, transits_7d, baseline_7d
               FROM v_pct_vs_baseline WHERE vessel_type <> 'all'""", con).to_csv(PBI / "fact_chokepoint_daily.csv", index=False)
pd.read_sql("SELECT * FROM fact_port_monthly", con).to_csv(PBI / "fact_port_monthly.csv", index=False)
for f in ["event_impact", "vessel_type_timing", "rerouting_did", "recovery_days", "forecast_daily", "forecast_gap",
          "anomaly_flags", "anomaly_eval", "country_impact", "port_impact", "port_clusters", "chokepoint_latest", "summary"]:
    shutil.copy(OUT / f"{f}.csv", PBI / f"{f}.csv")
print(f"Power BI tables written to {PBI}/ ({len(list(PBI.glob('*.csv')))} files)")


# %% 4. README findings: replace the text between the markers
readme = Path("README.md")
text = readme.read_text(encoding="utf-8")
START, END = "<!-- FINDINGS START -->", "<!-- FINDINGS END -->"
assert START in text and END in text, "README markers are missing"
body = findings_md.split("\n", 2)[2].strip()          # drop the '# Findings' title line
block = (f"{START}\n_Filled in by scripts/05_export.py from data to {H['last_date']}._\n\n"
         "| # | Question | Headline |\n|---|---|---|\n"
         + "\n".join(f"| {r.question} | {r.business_question} | {r.headline} |" for r in summary.itertuples())
         + "\n\n<details><summary>All findings</summary>\n\n" + body + "\n\n</details>\n" + END)
text = text[: text.index(START)] + block + text[text.index(END) + len(END):]
readme.write_text(text, encoding="utf-8")
print("README findings updated.")
con.close()
