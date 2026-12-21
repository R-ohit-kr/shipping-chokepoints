# %% [markdown]
# # When the sea lanes close: analysis
# Run from the project root:  python scripts/04_analysis.py   (after 03_build_database.py)
# In VS Code each "# %%" block runs as a notebook cell (Run Cell), so you can go step by step.
#
# Inputs : data/shipping.db (tables + SQL views from 03_build_database.py)
# Outputs: outputs/charts/*.png and these tables in outputs/:
#   chokepoint_latest.csv     Q1  where every chokepoint stands now against baseline
#   event_impact.csv          Q1  size and start day of each drop
#   vessel_type_timing.csv    Q3  which ship types left first and came back first
#   rerouting_did.csv         Q2  difference in differences, rerouted ships, extra ship-days
#   forecast_daily.csv        Q6  actual vs forecast with an 80% band, per event
#   forecast_gap.csv          Q6  ships and tonnes "missing" against the forecast
#   anomaly_flags.csv         Q7  every day flagged by the STL anomaly rule
#   anomaly_eval.csv          Q7  how fast the flag fired on each event, and false flags
#   country_impact.csv        Q4  country tonnage change per event, vs the typical port
#   port_impact.csv           Q4  same for ports
#   port_clusters.csv         Q4  K-means groups of ports by exposure
#   brent_lag_corr.csv        extra: Hormuz transits vs Brent price
#   headlines.json            one headline number per question (05_export.py uses it)
#   findings.md               plain-English findings

# %% 1. Setup
import json
import sqlite3
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")                      # save charts to files, no window needed
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tsa.seasonal import STL

warnings.filterwarnings("ignore", category=FutureWarning)

OUT = Path("outputs")
CHARTS = OUT / "charts"
CHARTS.mkdir(parents=True, exist_ok=True)
con = sqlite3.connect("data/shipping.db")

# Colours: grey for baseline, one strong blue for actual, light blue for forecast, red only for losses.
GREY, BLUE, LIGHT_BLUE, RED = "#9c9c9c", "#257de0", "#9cc3f0", "#ec4647"
TYPE_COLORS = {"container": "#257de0", "dry_bulk": "#f47230", "general_cargo": "#00b894",
               "roro": "#f2a600", "tanker": "#6a4ce2", "all": "#191919"}
TYPE_LABELS = {"container": "Container", "dry_bulk": "Dry bulk", "general_cargo": "General cargo",
               "roro": "Ro-ro (cars)", "tanker": "Tanker", "all": "All ships"}
plt.rcParams.update({"figure.dpi": 120, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6,
                     "axes.titleweight": "bold", "font.size": 9})

assumptions = pd.read_csv("data/reference/assumptions.csv").set_index("name")["value"]
DETOUR_DAYS = float(assumptions["cape_detour_extra_days"])

cp = pd.read_sql("SELECT * FROM dim_chokepoint", con).set_index("chokepoint_id")
CP_NAME = cp["chokepoint_name"].to_dict()
events_all = pd.read_sql("SELECT * FROM dim_event", con, parse_dates=["start_date", "end_date"])
bridge = pd.read_sql("SELECT * FROM bridge_event_chokepoint", con)
anchors = events_all[events_all["study_anchor"] == 1].set_index("event_id")
HITS = {e: bridge[(bridge.event_id == e) & (bridge.role == "hit")]["chokepoint_id"].tolist() for e in anchors.index}

pct_all = pd.read_sql("SELECT * FROM v_pct_vs_baseline WHERE vessel_type = 'all'", con, parse_dates=["date"])
LAST = pct_all["date"].max()
studied = sorted({c for v in HITS.values() for c in v} | {"chokepoint7"})
q = "SELECT * FROM v_pct_vs_baseline WHERE chokepoint_id IN ({})".format(",".join(f"'{c}'" for c in studied))
bytype = pd.read_sql(q, con, parse_dates=["date"])
print(f"{pct_all['chokepoint_id'].nunique()} chokepoints, {pct_all['date'].min():%d %b %Y} to {LAST:%d %b %Y}")

H = {"last_date": f"{LAST:%Y-%m-%d}"}       # headline numbers for 05_export.py
findings = []                               # plain-English lines for findings.md


def fmt_pct(x):
    return f"{x:+.0f}%" if pd.notna(x) else "n/a"


def sustained_first(s, cond, run=7):
    """First index label where cond is true for `run` days in a row (s is indexed by rel_day)."""
    ok = cond.astype(int).rolling(run).sum().shift(-(run - 1)) == run
    hits = s.index[ok.fillna(False).to_numpy()]
    return int(hits[0]) if len(hits) else None


def trailing_pct(df):
    """% vs baseline on a trailing 7 day average, so a drop is dated by data up to that day only."""
    t = df["transits"].rolling(7, min_periods=5).mean()
    b = df["baseline_transits"].rolling(7, min_periods=5).mean()
    return 100 * (t / b.replace(0, np.nan) - 1)


def ev_label(e):
    return f"{anchors.loc[e, 'short_name']} ({anchors.loc[e, 'start_date']:%d %b %Y})"


# %% 2. Overview: world transits through the 28 chokepoints, and where each stands now
world = (pct_all.groupby("date").agg(actual=("transits_7d", "sum"), baseline=("baseline_7d", "sum"),
                                     n=("transits_7d", "count")))
world = world[world["n"] == world["n"].max()]
fig, ax = plt.subplots(figsize=(11, 4.2))
ax.plot(world.index, world["baseline"], color=GREY, lw=1.2, label="Baseline (2019 and 2022 average)")
ax.plot(world.index, world["actual"], color=BLUE, lw=1.6, label="Actual, 7 day average")
for e, r in anchors.iterrows():
    ax.axvline(r["start_date"], color="#666666", lw=0.8, ls="--")
    ax.text(r["start_date"], ax.get_ylim()[1], f" {r['short_name']}", va="top", fontsize=8, color="#444444")
ax.set_ylabel("Ships a day, all 28 chokepoints")
ax.set_title("Daily ship transits through the world's 28 main chokepoints")
ax.legend(loc="lower left", frameon=False)
fig.tight_layout(); fig.savefig(CHARTS / "01_world_transits.png"); plt.close(fig)

latest = pct_all[pct_all["date"] > LAST - pd.Timedelta(days=28)].groupby("chokepoint_id").agg(
    ships_per_day_last_28d=("transits", "mean"), baseline_per_day=("baseline_transits", "mean"))
latest["pct_vs_baseline"] = 100 * (latest["ships_per_day_last_28d"] / latest["baseline_per_day"] - 1)
latest = latest.join(cp[["chokepoint_name", "latitude", "longitude"]]).round(2).sort_values("pct_vs_baseline")
latest.to_csv(OUT / "chokepoint_latest.csv")
w_last = world.iloc[-28:]
H["world_pct_last_28d"] = round(100 * (w_last["actual"].sum() / w_last["baseline"].sum() - 1), 1)
for c, key in [("chokepoint6", "hormuz"), ("chokepoint1", "suez"), ("chokepoint2", "panama"),
               ("chokepoint4", "bab_el_mandeb"), ("chokepoint7", "cape")]:
    if c in latest.index:
        H[f"{key}_pct_last_28d"] = round(float(latest.loc[c, "pct_vs_baseline"]), 2)
findings.append(f"In the 28 days to {LAST:%d %b %Y}, ships through all 28 chokepoints were "
                f"{fmt_pct(H['world_pct_last_28d'])} against the 2019 and 2022 baseline. Hormuz was "
                f"{fmt_pct(H.get('hormuz_pct_last_28d'))}, Suez {fmt_pct(H.get('suez_pct_last_28d'))}, "
                f"Bab el-Mandeb {fmt_pct(H.get('bab_el_mandeb_pct_last_28d'))}, Cape of Good Hope "
                f"{fmt_pct(H.get('cape_pct_last_28d'))} and Panama {fmt_pct(H.get('panama_pct_last_28d'))}.")


# %% 3. Q1 and Q3: event study. How deep was each drop, when did it start, which ship types left first?
bytype["rel_day"] = 0
impact_rows, timing_rows = [], []
for e, ev in anchors.iterrows():
    start = ev["start_date"]
    cps = HITS[e] + bridge[(bridge.event_id == e) & (bridge.role == "detour")]["chokepoint_id"].tolist()
    fig, axes = plt.subplots(1, len(cps), figsize=(5.2 * len(cps), 4), sharey=True, squeeze=False)
    for ax, c in zip(axes[0], cps):
        d = bytype[(bytype.chokepoint_id == c)].copy()
        d["rel_day"] = (d["date"] - start).dt.days
        win = d[d["rel_day"].between(-60, 180)]
        for t in ["container", "dry_bulk", "general_cargo", "roro", "tanker", "all"]:
            s = win[win.vessel_type == t].set_index("rel_day")["pct_vs_baseline_7d"]
            ax.plot(s.index, s.values, color=TYPE_COLORS[t], lw=2.2 if t == "all" else 1.2,
                    label=TYPE_LABELS[t], alpha=1 if t == "all" else 0.85)
        ax.axhline(0, color=GREY, lw=1)
        ax.axvline(0, color="#666666", lw=0.8, ls="--")
        role = "detour" if c not in HITS[e] else "hit"
        ax.set_title(f"{CP_NAME[c]} ({role})")
        ax.set_xlabel(f"Days from {start:%d %b %Y}")
        # Impact numbers, all ships, and timing per ship type
        a = d[d.vessel_type == "all"].set_index("rel_day")
        if role == "hit":
            post = a.loc[30:90] if a.index.max() >= 30 else a.loc[0:]
            # From day -7 only: traffic can already be low for other reasons well before the event.
            tr_a = trailing_pct(a).loc[-7:]
            drop_start = sustained_first(tr_a, tr_a < -15)
            impact_rows.append({
                "event_id": e, "event": ev["short_name"], "chokepoint": CP_NAME[c], "start_date": f"{start:%Y-%m-%d}",
                "drop_start_rel_day": drop_start,
                "drop_start_date": f"{start + pd.Timedelta(days=drop_start):%Y-%m-%d}" if drop_start is not None else None,
                "baseline_ships_per_day": round(post["baseline_transits"].mean(), 1),
                "actual_ships_per_day_d30_90": round(post["transits"].mean(), 1),
                "pct_transits_d30_90": round(100 * (post["transits"].mean() / post["baseline_transits"].mean() - 1), 1),
                "pct_tonnes_d30_90": round(100 * (post["capacity_tonnes"].mean() / post["baseline_capacity"].mean() - 1), 1),
                "worst_pct_28d": round(a.loc[0:365, "pct_vs_baseline_28d"].min(), 1),
                "worst_pct_7d": round(a.loc[0:180, "pct_vs_baseline_7d"].min(), 1),
            })
            for t in ["container", "dry_bulk", "general_cargo", "roro", "tanker"]:
                s = d[d.vessel_type == t].set_index("rel_day")
                tr_s = trailing_pct(s).loc[-7:]
                left = sustained_first(tr_s, tr_s < -25)
                back = None
                if left is not None:
                    # Same rule as v_recovery_days: after the low point, and lasting 28 days
                    after = s.loc[left:, "pct_vs_baseline_28d"].astype(float)
                    after = after.loc[after.idxmin():]
                    back = sustained_first(after, after >= -10, run=28)
                timing_rows.append({"event_id": e, "event": ev["short_name"], "chokepoint": CP_NAME[c],
                                    "vessel_type": t, "left_rel_day": left, "back_rel_day": back,
                                    "baseline_ships_per_day": round(s["baseline_transits"].mean(), 1)})
    axes[0][0].set_ylabel("% vs baseline (7 day average)")
    axes[0][-1].legend(frameon=False, fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.suptitle(f"{ev['event_name']}: ship transits against normal, by vessel type", fontweight="bold")
    fig.tight_layout(); fig.savefig(CHARTS / f"02_event_study_{ev['short_name'].lower().replace(' ', '_')}.png")
    plt.close(fig)

impact = pd.DataFrame(impact_rows)
impact.to_csv(OUT / "event_impact.csv", index=False)
timing = pd.DataFrame(timing_rows)
timing.to_csv(OUT / "vessel_type_timing.csv", index=False)
print(impact.to_string(index=False))

for _, r in impact.iterrows():
    when = (f"the drop started on {r['drop_start_date']} (day {r['drop_start_rel_day']:+d})"
            if pd.notna(r["drop_start_rel_day"]) else "traffic never stayed 15% below normal for a week")
    findings.append(f"{r['event']} at {r['chokepoint']}: days 30 to 90 averaged {r['actual_ships_per_day_d30_90']} ships a "
                    f"day against a normal {r['baseline_ships_per_day']} ({fmt_pct(r['pct_transits_d30_90'])} ships, "
                    f"{fmt_pct(r['pct_tonnes_d30_90'])} tonnes); the worst 28 days in the first year were "
                    f"{fmt_pct(r['worst_pct_28d'])}; {when}.")
for (e, c), g in timing.groupby(["event_id", "chokepoint"], sort=False):
    g = g[g["baseline_ships_per_day"] >= 1]                 # ignore types with almost no traffic
    left = g.dropna(subset=["left_rel_day"]).sort_values("left_rel_day")
    back = g.dropna(subset=["back_rel_day"]).sort_values("back_rel_day")
    if len(left):
        first_left = left[left.left_rel_day == left.left_rel_day.min()]["vessel_type"].map(TYPE_LABELS)
        line = (f"{anchors.loc[e, 'short_name']} at {c}: {' and '.join(first_left)} left first "
                f"(day {int(left.left_rel_day.min()):+d})")
        if len(back):
            line += f"; {TYPE_LABELS[back.iloc[0]['vessel_type']]} came back first (day {int(back.iloc[0]['back_rel_day']):+d})"
        stayed = set(left["vessel_type"]) - set(back["vessel_type"])
        if stayed:
            line += f"; not back yet: {', '.join(TYPE_LABELS[t] for t in sorted(stayed))}"
        findings.append(line + ".")
H["event_impact"] = impact.set_index("chokepoint")[["event", "pct_transits_d30_90", "pct_tonnes_d30_90",
                                                     "drop_start_date"]].to_dict("index")


# %% 4. Q2: rerouting. Difference in differences, Suez and Cape against unaffected chokepoints
# Each day's transits are divided by that day's baseline (removes seasonality). Then we compare
# the change from before the attacks to the first full year after, against control chokepoints
# far from the Red Sea, so a world-wide rise or fall in shipping isn't counted as rerouting.
SUEZ, CAPE = "chokepoint1", "chokepoint7"
CONTROLS = ["chokepoint5", "chokepoint11", "chokepoint12"]      # Malacca, Taiwan, Korea straits
red = anchors.loc["E2"]
PRE = (pd.Timestamp("2023-06-15"), events_all.set_index("event_id").loc["E1", "start_date"] - pd.Timedelta(days=1))
POST = (pd.Timestamp("2024-01-01"), min(pd.Timestamp("2024-12-31"), LAST))
did = pct_all[pct_all.chokepoint_id.isin([SUEZ, CAPE] + CONTROLS)].copy()
did["ratio"] = did["transits"] / did["baseline_transits"]
did["post"] = did["date"].between(*POST).astype(int)
did = did[did["date"].between(*PRE) | did["date"].between(*POST)].dropna(subset=["ratio"])
did["suez"] = (did.chokepoint_id == SUEZ).astype(int)
did["cape"] = (did.chokepoint_id == CAPE).astype(int)
model = smf.ols("ratio ~ C(chokepoint_id) + post + post:suez + post:cape", data=did).fit(cov_type="HC1")
post_base = did[did.post == 1].groupby("chokepoint_id")["baseline_transits"].mean()
suez_eff = model.params["post:suez"] * post_base[SUEZ]           # ships a day vs controls
cape_eff = model.params["post:cape"] * post_base[CAPE]
ci = model.conf_int().loc[["post:suez", "post:cape"]]
rerouted_per_day = max(0.0, min(-suez_eff, cape_eff))            # the matched part
post_days = (POST[1] - POST[0]).days + 1
rerouted_total = rerouted_per_day * post_days
pre_suez = pct_all[(pct_all.chokepoint_id == SUEZ) & pct_all["date"].between(*PRE)]
tonnes_per_ship = pre_suez["capacity_tonnes"].sum() / pre_suez["transits"].sum()
extra_ship_days = rerouted_total * DETOUR_DAYS
extra_tonne_days = extra_ship_days * tonnes_per_ship
did_out = pd.DataFrame([{
    "pre_window": f"{PRE[0]:%Y-%m-%d} to {PRE[1]:%Y-%m-%d}", "post_window": f"{POST[0]:%Y-%m-%d} to {POST[1]:%Y-%m-%d}",
    "controls": ", ".join(CP_NAME[c] for c in CONTROLS),
    "suez_change_ships_per_day": round(suez_eff, 1),
    "suez_ci_low": round(ci.loc["post:suez", 0] * post_base[SUEZ], 1), "suez_ci_high": round(ci.loc["post:suez", 1] * post_base[SUEZ], 1),
    "cape_change_ships_per_day": round(cape_eff, 1),
    "cape_ci_low": round(ci.loc["post:cape", 0] * post_base[CAPE], 1), "cape_ci_high": round(ci.loc["post:cape", 1] * post_base[CAPE], 1),
    "rerouted_ships_per_day": round(rerouted_per_day, 1), "post_days": post_days,
    "rerouted_ships_total": round(rerouted_total), "detour_extra_days_assumed": DETOUR_DAYS,
    "extra_ship_days": round(extra_ship_days), "avg_tonnes_per_suez_ship": round(tonnes_per_ship),
    "extra_tonne_days_bn": round(extra_tonne_days / 1e9, 1)}])
did_out.to_csv(OUT / "rerouting_did.csv", index=False)
print(did_out.T.to_string(header=False))
H["rerouting"] = did_out.iloc[0].to_dict()
findings.append(f"Rerouting (difference in differences against {did_out.loc[0, 'controls']}): in {POST[0]:%Y}, Suez "
                f"lost {-suez_eff:.0f} ships a day and the Cape of Good Hope gained {cape_eff:.0f}. The matched part, "
                f"about {rerouted_per_day:.0f} ships a day or {rerouted_total:,.0f} ships over the year, is our estimate of "
                f"rerouted ships. At {DETOUR_DAYS:.0f} extra days each (IMF's figure, an assumption, not measured voyages) "
                f"that is {extra_ship_days:,.0f} extra ship-days and about {extra_tonne_days / 1e9:,.1f} billion tonne-days.")

rr = pd.read_sql("SELECT * FROM v_rerouting", con, parse_dates=["date"])
wk = pct_all[pct_all.chokepoint_id.isin([SUEZ, CAPE]) & (pct_all["date"] >= "2023-01-01")]
wk = wk.set_index("date").groupby("chokepoint_id")["transits"].resample("W").mean().unstack(0)
fig, (a1, a2) = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True)
a1.plot(wk.index, wk[SUEZ], color=BLUE, lw=1.8, label="Suez Canal")
a1.plot(wk.index, wk[CAPE], color="#f47230", lw=1.8, label="Cape of Good Hope")
a1.axvline(red["start_date"], color="#666666", ls="--", lw=0.8)
a1.set_ylabel("Ships a day (weekly average)"); a1.legend(frameon=False)
a1.set_title("Suez traffic moved to the Cape of Good Hope after the Red Sea attacks")
a2.plot(rr["date"], rr["suez_shortfall_running"], color=RED, lw=1.8, label="Suez: running shortfall vs baseline")
a2.plot(rr["date"], rr["cape_surplus_running"], color="#f47230", lw=1.8, label="Cape: running surplus vs baseline")
a2.set_ylabel("Ships since 15 Dec 2023"); a2.legend(frameon=False)
fig.tight_layout(); fig.savefig(CHARTS / "03_rerouting_suez_cape.png"); plt.close(fig)


# %% 5. Q5: recovery days (from the SQL view)
rec = pd.read_sql("SELECT * FROM v_recovery_days", con)
rec.to_csv(OUT / "recovery_days.csv", index=False)
print(rec.to_string(index=False))
for _, r in rec.iterrows():
    if pd.notna(r["recovery_days"]):
        now = (f" It has since dropped again, to {fmt_pct(r['latest_pct_28d'])} in the latest 28 days."
               if "below again" in r["status"] else "")
        findings.append(f"{r['event_short_name']}: {r['chokepoint_name']} took {int(r['recovery_days'])} days to get back "
                        f"within 10% of baseline and stay there for 28 days, from {r['recovery_date']}.{now}")
    else:
        findings.append(f"{r['event_short_name']}: {r['chokepoint_name']} has {r['status']} "
                        f"(worst 28 day average {fmt_pct(r['worst_pct_28d'])}, latest {fmt_pct(r['latest_pct_28d'])}).")
H["recovery"] = rec.set_index("chokepoint_name")[["event_short_name", "recovery_days", "status"]].to_dict("index")


# %% 6. Q6: what would have happened? Holt-Winters counterfactual forecast
# Train on the 365 days before each event (level + weekly pattern), forecast the event period,
# and compare with what really happened. 500 simulated paths give an 80% band.
# No trend term on purpose: with a trend, a year-long simulation drifts so far that the band
# becomes useless (tested). "Traffic stays at its pre-event level" is the counterfactual.
def hw_fit(series):
    return ExponentialSmoothing(series, trend=None, seasonal="add", seasonal_periods=7,
                                initialization_method="estimated").fit()


fc_rows, gap_rows = [], []
for e, ev in anchors.iterrows():
    start = ev["start_date"]
    horizon = int(min(365, (LAST - start).days + 1))
    for c in HITS[e]:
        s = pct_all[pct_all.chokepoint_id == c].set_index("date").asfreq("D")
        res = {}
        for col, unit in [("transits", "ships"), ("capacity_tonnes", "tonnes")]:
            y = s[col].interpolate(limit_direction="both")
            train = y[start - pd.Timedelta(days=365): start - pd.Timedelta(days=1)]
            # Hold-out check on the last 28 pre-event days, so we know the model is sensible
            ho = hw_fit(train.iloc[:-28])
            mape = float(np.mean(np.abs(ho.forecast(28).values - train.iloc[-28:].values) / train.iloc[-28:].clip(lower=1).values) * 100)
            fit = hw_fit(train)
            fc = fit.forecast(horizon).clip(lower=0)
            sims = np.clip(fit.simulate(horizon, repetitions=500, error="add", anchor="end", random_state=1), 0, None)
            actual = y[start: start + pd.Timedelta(days=horizon - 1)]
            res[unit] = dict(fc=fc, lo=np.percentile(sims, 10, axis=1),
                             hi=np.percentile(sims, 90, axis=1), actual=actual, mape=mape,
                             sum_lo=np.percentile(sims.sum(axis=0), 10), sum_hi=np.percentile(sims.sum(axis=0), 90))
        r = res["ships"]
        fc_rows.append(pd.DataFrame({"event_id": e, "event": ev["short_name"], "chokepoint": CP_NAME[c],
                                     "date": r["fc"].index, "actual_ships": r["actual"].values,
                                     "forecast_ships": r["fc"].values.round(2), "forecast_lo80": r["lo"].round(2),
                                     "forecast_hi80": r["hi"].round(2)}))
        gap_rows.append({"event_id": e, "event": ev["short_name"], "chokepoint": CP_NAME[c],
                         "days": horizon, "holdout_mape_pct": round(r["mape"], 1),
                         "forecast_ships": round(r["fc"].sum()), "actual_ships": round(r["actual"].sum()),
                         "gap_ships": round(r["fc"].sum() - r["actual"].sum()),
                         "gap_ships_lo80": round(r["sum_lo"] - r["actual"].sum()),
                         "gap_ships_hi80": round(r["sum_hi"] - r["actual"].sum()),
                         "gap_pct": round(100 * (r["actual"].sum() / r["fc"].sum() - 1), 1),
                         "gap_tonnes_mn": round((res["tonnes"]["fc"].sum() - res["tonnes"]["actual"].sum()) / 1e6, 1)})
fc_daily = pd.concat(fc_rows, ignore_index=True)
fc_daily.to_csv(OUT / "forecast_daily.csv", index=False)
gap = pd.DataFrame(gap_rows)
gap.to_csv(OUT / "forecast_gap.csv", index=False)
print(gap.to_string(index=False))

pairs = fc_daily.groupby(["event", "chokepoint"], sort=False)
fig, axes = plt.subplots(len(pairs), 1, figsize=(11, 2.9 * len(pairs)), squeeze=False)
for ax, ((evn, c), g) in zip(axes[:, 0], pairs):
    ax.fill_between(g["date"], g["forecast_lo80"], g["forecast_hi80"], color=LIGHT_BLUE, alpha=0.45, lw=0,
                    label="Forecast 80% band")
    ax.plot(g["date"], g["forecast_ships"], color=LIGHT_BLUE, lw=1.6, ls="--", label="Forecast (trained before the event)")
    ax.plot(g["date"], g["actual_ships"].rolling(7, center=True).mean(), color=BLUE, lw=1.8, label="Actual, 7 day average")
    ax.set_title(f"{evn}: {c}"); ax.set_ylabel("Ships a day")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
axes[0, 0].legend(frameon=False, loc="upper right")
fig.tight_layout(); fig.savefig(CHARTS / "04_counterfactual_forecast.png"); plt.close(fig)
for _, r in gap.iterrows():
    findings.append(f"{r['event']} at {r['chokepoint']}: over {r['days']} days, {r['gap_ships']:,} fewer ships passed than "
                    f"the pre-event forecast ({r['gap_pct']:+.0f}%; 80% range {r['gap_ships_lo80']:,} to "
                    f"{r['gap_ships_hi80']:,}), about {r['gap_tonnes_mn']:,.0f} million tonnes of capacity. "
                    f"Hold-out error before the event: {r['holdout_mape_pct']}%.")
H["forecast_gap"] = gap.set_index("chokepoint")[["event", "days", "gap_ships", "gap_pct", "gap_tonnes_mn"]].to_dict("index")


# %% 7. Q7: early warning with STL anomaly flags
# STL splits each chokepoint's daily ships into trend + weekly pattern + remainder. A day is flagged
# when the remainder is more than 3 robust standard deviations below normal. "Calm" days (no event
# nearby, not Covid) tell us how often the flag fires for nothing.
THRESH = float(assumptions["anomaly_threshold_sd"])
ev_cp = events_all.merge(bridge, on="event_id")
flag_rows, calm_rows, level_starts = [], [], {}
for c in pct_all["chokepoint_id"].unique():
    s = pct_all[pct_all.chokepoint_id == c].set_index("date")["transits"].asfreq("D")
    y = s.interpolate(limit_direction="both")
    stl = STL(y, period=7, robust=True).fit()
    calm = ~((y.index >= "2020-03-01") & (y.index <= "2021-12-31"))
    for _, r in ev_cp[ev_cp.chokepoint_id == c].iterrows():
        calm &= ~((y.index >= r["start_date"] - pd.Timedelta(days=30)) & (y.index <= r["start_date"] + pd.Timedelta(days=365)))
    resid = stl.resid
    mad = np.median(np.abs(resid[calm] - np.median(resid[calm])))
    sd = 1.4826 * mad if mad > 0 else resid[calm].std()
    z = resid / sd
    flagged = (z < -THRESH) & s.notna()
    calm_years = calm.sum() / 365.25
    # Rule B, a plain level rule: the trailing 7 day average falls 30% below baseline.
    # STL is good at single bad days, but a sudden step down gets absorbed into its trend.
    bdf = pct_all[pct_all.chokepoint_id == c].set_index("date").asfreq("D")
    below = (trailing_pct(bdf) < -30).reindex(y.index, fill_value=False)
    starts = below & ~below.shift(1, fill_value=False)
    level_starts[c] = starts[starts].index
    calm_rows.append({"chokepoint_id": c, "calm_years": calm_years, "false_flags": int((flagged & calm).sum()),
                      "false_level_alerts": int((starts & calm).sum())})
    flag_rows.append(pd.DataFrame({"date": y.index[flagged], "chokepoint_id": c, "chokepoint": CP_NAME[c],
                                   "transits": s[flagged].values, "expected": (stl.trend + stl.seasonal)[flagged].round(1).values,
                                   "z": z[flagged].round(2).values, "calm_period": calm[flagged]}))
flags = pd.concat(flag_rows, ignore_index=True)
flags.to_csv(OUT / "anomaly_flags.csv", index=False)
calm_df = pd.DataFrame(calm_rows)
false_rate = calm_df["false_flags"].sum() / calm_df["calm_years"].sum()

eval_rows = []
for e, ev in anchors.iterrows():
    for c in HITS[e]:
        # A flag counts as catching the event from 7 days before its start (early signs) to 60 days after
        f = flags[(flags.chokepoint_id == c) & flags["date"].between(ev["start_date"] - pd.Timedelta(days=7),
                                                                     ev["start_date"] + pd.Timedelta(days=60))]
        cr = calm_df.set_index("chokepoint_id").loc[c]
        lv = [d for d in level_starts[c] if ev["start_date"] - pd.Timedelta(days=7) <= d <= ev["start_date"] + pd.Timedelta(days=60)]
        eval_rows.append({"event_id": e, "event": ev["short_name"], "chokepoint": CP_NAME[c],
                          "first_flag_date": f"{f['date'].min():%Y-%m-%d}" if len(f) else None,
                          "days_after_start": int((f["date"].min() - ev["start_date"]).days) if len(f) else None,
                          "flags_in_window": len(f),
                          "false_flags_per_year_here": round(cr["false_flags"] / cr["calm_years"], 1),
                          "level_alert_date": f"{lv[0]:%Y-%m-%d}" if lv else None,
                          "level_alert_days_after_start": int((lv[0] - ev["start_date"]).days) if lv else None,
                          "false_level_alerts_per_year_here": round(cr["false_level_alerts"] / cr["calm_years"], 2)})
anom = pd.DataFrame(eval_rows)
anom.to_csv(OUT / "anomaly_eval.csv", index=False)
print(anom.to_string(index=False))
false_level = calm_df["false_level_alerts"].sum() / calm_df["calm_years"].sum()
H["anomaly"] = {"false_flags_per_chokepoint_year": round(false_rate, 1),
                "false_level_alerts_per_chokepoint_year": round(false_level, 2),
                "events": anom.set_index("chokepoint")[["event", "days_after_start"]].to_dict("index")}
for _, r in anom.iterrows():
    stl_txt = (f"the STL flag first fired on {r['first_flag_date']} (day {int(r['days_after_start']):+d})"
               if pd.notna(r["days_after_start"]) else "the STL flag never fired between day -7 and day +60")
    lvl_txt = (f"the 30% level rule fired on {r['level_alert_date']} (day {int(r['level_alert_days_after_start']):+d})"
               if pd.notna(r["level_alert_days_after_start"]) else "the 30% level rule never fired")
    findings.append(f"Early warning, {r['event']} at {r['chokepoint']}: {stl_txt}; {lvl_txt}.")
findings.append(f"In calm periods the STL flag fired about {false_rate:.1f} times per chokepoint per year for nothing, "
                f"and the level rule {false_level:.2f} times. STL is built to catch odd single days, the level "
                f"rule to catch a lasting drop.")

fig, axes = plt.subplots(len(anom), 1, figsize=(11, 2.8 * len(anom)), squeeze=False)
for ax, (_, r) in zip(axes[:, 0], anom.iterrows()):
    c = cp.index[cp.chokepoint_name == r["chokepoint"]][0]
    start = anchors.loc[r["event_id"], "start_date"]
    s = pct_all[(pct_all.chokepoint_id == c) & pct_all["date"].between(start - pd.Timedelta(days=120),
                                                                       start + pd.Timedelta(days=120))]
    f = flags[(flags.chokepoint_id == c) & flags["date"].between(s["date"].min(), s["date"].max())]
    ax.plot(s["date"], s["transits"], color=BLUE, lw=1.2, label="Ships a day")
    ax.scatter(f["date"], f["transits"], color=RED, s=22, zorder=3, edgecolor="white", lw=1, label="Anomaly flag")
    ax.axvline(start, color="#666666", ls="--", lw=0.8)
    ax.set_title(f"{r['event']}: {r['chokepoint']}"); ax.set_ylabel("Ships a day")
axes[0, 0].legend(frameon=False, loc="lower left")
fig.tight_layout(); fig.savefig(CHARTS / "05_anomaly_flags.png"); plt.close(fig)


# %% 8. Q4: which countries and ports lost the most trade tonnes?
# Shipping grew between the baseline years and the events, so we also compare each port with the
# typical (median) port in the same window: "pct_vs_typical_port" is the part that is the port's own.
port = pd.read_sql("SELECT * FROM v_port_loss_rank", con)
country = pd.read_sql("SELECT * FROM v_country_loss_rank", con)
MIN_BASE = port["baseline_tonnes"].quantile(0.25)          # ignore the smallest quarter, too noisy
typical = port[port.baseline_tonnes >= MIN_BASE].groupby("event_id")["pct_change"].median().rename("typical_port_pct")
port = port.merge(typical, on="event_id")
port["pct_vs_typical_port"] = (port["pct_change"] - port["typical_port_pct"]).round(1)
country = country.merge(typical, on="event_id")
country["pct_vs_typical_port"] = (country["pct_change"] - country["typical_port_pct"]).round(1)
port.to_csv(OUT / "port_impact.csv", index=False)
country.to_csv(OUT / "country_impact.csv", index=False)

# Can a country's change be put down to the shock? If two events rank countries almost the same way,
# the ranking mostly shows long-run change since the baseline years, not the shock.
wide = country.pivot(index="country_iso3", columns="event_id", values="pct_change")
corr = wide.corr()
SHARED = {e: [o for o in corr.columns if o != e and corr.loc[e, o] > 0.8] for e in corr.columns}
print("Correlation of country changes between events:\n", corr.round(2).to_string())

H["country_impact"] = {}
evs = list(anchors.index)
fig, axes = plt.subplots(1, len(evs), figsize=(5.4 * len(evs), 4.6), squeeze=False)
for ax, e in zip(axes[0], evs):
    c = country[country.event_id == e].sort_values("change_tonnes")
    top = c.head(10).iloc[::-1]
    ax.barh(top["country_name"].fillna(top["country_iso3"]), top["change_tonnes"] / 1e6,
            color=[RED if v < 0 else BLUE for v in top["change_tonnes"]], height=0.7)
    ax.set_title(f"{anchors.loc[e, 'short_name']}: the 10 countries that lost most")
    ax.set_xlabel("Change vs baseline, million tonnes (event window)")
    p = port[(port.event_id == e) & (port.baseline_tonnes >= MIN_BASE)]
    loser_c, gainer_c = c.iloc[0], c.iloc[-1]
    loser_p = p.sort_values("change_tonnes").iloc[0] if len(p) else None
    gainer_p = p.sort_values("change_tonnes").iloc[-1] if len(p) else None
    H["country_impact"][anchors.loc[e, "short_name"]] = {
        "window": f"{anchors.loc[e, 'port_window_start']} to {anchors.loc[e, 'port_window_end']}",
        "same_pattern_as": [anchors.loc[o, "short_name"] for o in SHARED[e]],
        "top_loser_country": loser_c["country_name"], "top_loser_mt": round(loser_c["change_tonnes"] / 1e6, 1),
        "top_loser_pct": loser_c["pct_change"],
        "top_gainer_country": gainer_c["country_name"], "top_gainer_mt": round(gainer_c["change_tonnes"] / 1e6, 1)}
    if loser_p is not None:
        findings.append(f"{anchors.loc[e, 'short_name']} ({anchors.loc[e, 'port_window_start'][:7]} to "
                        f"{anchors.loc[e, 'port_window_end'][:7]}): {loser_c['country_name']} lost the most tonnes "
                        f"({loser_c['change_tonnes'] / 1e6:,.1f} million, {fmt_pct(loser_c['pct_change'])}); the biggest port loser was "
                        f"{loser_p['port_name']} ({loser_p['change_tonnes'] / 1e6:,.1f} million t). {gainer_c['country_name']} "
                        f"gained the most ({gainer_c['change_tonnes'] / 1e6:+,.1f} million t), led by port "
                        f"{gainer_p['port_name']}. The typical port changed {fmt_pct(typical.get(e))} in the same months."
                        + (f" Caution: countries moved almost the same way in the "
                           f"{' and '.join(anchors.loc[o, 'short_name'] for o in SHARED[e])} window, so these changes "
                           f"can't be put down to this shock." if SHARED[e] else ""))
fig.tight_layout(); fig.savefig(CHARTS / "06_country_losses.png"); plt.close(fig)


# %% 9. Q4: K-means clusters of ports by exposure
dport = pd.read_sql("SELECT * FROM dim_port", con).set_index("port_id")
calls = pd.read_sql("""SELECT f.port_id, f.vessel_type, SUM(f.port_calls) AS calls
                       FROM fact_port_monthly f JOIN dim_month m ON m.month_key = f.month_key
                       WHERE m.year IN (2019, 2022) GROUP BY f.port_id, f.vessel_type""", con)
calls = calls.pivot(index="port_id", columns="vessel_type", values="calls").fillna(0)
feat = pd.DataFrame({"tanker_share": calls["tanker"] / calls.sum(axis=1).replace(0, np.nan)})
for e in evs:
    col = f"chg_{anchors.loc[e, 'short_name'].lower().replace(' ', '_')}"
    feat[col] = port[(port.event_id == e) & (port.baseline_tonnes >= MIN_BASE)].set_index("port_id")["pct_vs_typical_port"]
hit_cps = cp.loc[[c for c in studied if c != "chokepoint7"]]


def haversine(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, [lat1, lon1, lat2, lon2])
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * np.arcsin(np.sqrt(a))


dist = np.column_stack([haversine(dport["latitude"], dport["longitude"], r.latitude, r.longitude)
                        for _, r in hit_cps.iterrows()])
feat["km_to_nearest_hit_chokepoint"] = pd.Series(dist.min(axis=1), index=dport.index)
feat = feat.dropna()
chg_cols = [c for c in feat.columns if c.startswith("chg_")]
feat[chg_cols] = feat[chg_cols].clip(-100, 150)
feat["log_km"] = np.log10(feat["km_to_nearest_hit_chokepoint"] + 50)
X = StandardScaler().fit_transform(feat[["tanker_share", "log_km"] + chg_cols])

ks, inertia, sil = range(2, 8), [], []
for k in ks:
    km = KMeans(n_clusters=k, n_init=20, random_state=42).fit(X)
    inertia.append(km.inertia_); sil.append(silhouette_score(X, km.labels_))
best_k = max(range(3, 7), key=lambda k: sil[k - 2])
km = KMeans(n_clusters=best_k, n_init=20, random_state=42).fit(X)
feat["cluster"] = km.labels_
fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.4))
a1.plot(list(ks), inertia, color=BLUE, marker="o"); a1.set_title("Elbow"); a1.set_xlabel("k"); a1.set_ylabel("Inertia")
a2.plot(list(ks), sil, color=BLUE, marker="o"); a2.axvline(best_k, color=GREY, ls="--")
a2.set_title(f"Silhouette (k = {best_k} chosen)"); a2.set_xlabel("k")
fig.tight_layout(); fig.savefig(CHARTS / "07_kmeans_choice.png"); plt.close(fig)

# Name each cluster in plain words from its average features
cent = feat.groupby("cluster")[["tanker_share", "km_to_nearest_hit_chokepoint"] + chg_cols].mean()
names, used = {}, set()
near = cent["km_to_nearest_hit_chokepoint"].idxmin()    # a group held together by distance, not by its losses
if cent.loc[near, "km_to_nearest_hit_chokepoint"] < feat["km_to_nearest_hit_chokepoint"].mean() / 2:
    names[near] = "Near a hit chokepoint"; used.add(near)
for col, label in [("chg_hormuz", "Hit by Hormuz"), ("chg_red_sea", "Hit by Red Sea crisis"), ("chg_panama", "Hit by Panama drought")]:
    if col in cent:
        k = cent[col].drop(list(used), errors="ignore").idxmin() if len(cent.drop(list(used), errors="ignore")) else None
        if k is not None and cent.loc[k, col] < -15:
            names[k] = label; used.add(k)
rest = cent.drop(list(used))
rest = rest[rest[chg_cols].mean(axis=1) <= 10]           # ports that grew are named "Gained traffic" below
if len(rest):
    k = rest["tanker_share"].idxmax()
    if rest.loc[k, "tanker_share"] > feat["tanker_share"].median() * 1.3:
        names[k] = "Tanker-heavy ports"; used.add(k)
for k in cent.index:
    if k not in names:
        names[k] = "Gained traffic" if cent.loc[k, chg_cols].mean() > 10 else "Little change"
seen = {}
for k in sorted(names):                     # keep names unique
    seen[names[k]] = seen.get(names[k], 0) + 1
    if seen[names[k]] > 1:
        names[k] = f"{names[k]} ({seen[names[k]]})"
feat["cluster_name"] = feat["cluster"].map(names)
out_clusters = feat.join(dport[["port_name", "country", "country_iso3", "latitude", "longitude"]]).round(3)
out_clusters.to_csv(OUT / "port_clusters.csv")
cent["cluster_name"] = cent.index.map(names)
cent["ports"] = feat.groupby("cluster").size()
print(cent.round(1).to_string())

order = cent.sort_values("ports", ascending=False).index
fig, axes = plt.subplots(1, len(order), figsize=(3.4 * len(order), 2.8), sharey=True, squeeze=False)
for ax, k in zip(axes[0], order):
    ax.scatter(out_clusters["longitude"], out_clusters["latitude"], s=6, color="#d9d9d9", lw=0)
    sel = out_clusters[out_clusters.cluster == k]
    ax.scatter(sel["longitude"], sel["latitude"], s=12, color=BLUE, edgecolor="white", lw=0.5)
    ax.set_title(f"{names[k]} ({len(sel)})", fontsize=8.5); ax.set_xticks([]); ax.set_yticks([])
fig.suptitle("Port exposure clusters (K-means)", fontweight="bold")
fig.tight_layout(); fig.savefig(CHARTS / "08_port_clusters_map.png"); plt.close(fig)
H["clusters"] = {names[k]: int(cent.loc[k, "ports"]) for k in cent.index}
findings.append(f"K-means (k = {best_k}, chosen by silhouette) groups {len(feat)} ports into: "
                + "; ".join(f"{names[k]} ({int(cent.loc[k, 'ports'])} ports)" for k in order) + ".")


# %% 10. Extra: Hormuz transits and the Brent oil price (context, not cause)
brent = pd.read_sql("SELECT d.date, b.brent_usd FROM ref_brent_daily b JOIN dim_date d ON d.date_key = b.date_key",
                    con, parse_dates=["date"]).set_index("date")["brent_usd"]
hz = pct_all[pct_all.chokepoint_id == "chokepoint6"].set_index("date")["transits_7d"]
both = pd.concat([hz, brent], axis=1, keys=["hormuz", "brent"])["2025-07-01":]
both["brent"] = both["brent"].ffill()
lag = pd.DataFrame({"lag_days": range(15),
                    "corr": [both["hormuz"].corr(both["brent"].shift(-L)) for L in range(15)]}).round(3)
lag.to_csv(OUT / "brent_lag_corr.csv", index=False)
fig, (a1, a2) = plt.subplots(2, 1, figsize=(11, 5.2), sharex=True)
a1.plot(both.index, both["hormuz"], color=BLUE, lw=1.6); a1.set_ylabel("Hormuz ships a day (7d)")
a1.axvline(anchors.loc["E6", "start_date"], color="#666666", ls="--", lw=0.8)
a1.set_title("Strait of Hormuz traffic and the Brent oil price")
a2.plot(both.index, both["brent"], color="#191919", lw=1.4); a2.set_ylabel("Brent, USD a barrel")
a2.axvline(anchors.loc["E6", "start_date"], color="#666666", ls="--", lw=0.8)
fig.tight_layout(); fig.savefig(CHARTS / "09_hormuz_brent.png"); plt.close(fig)
best = lag.loc[lag["corr"].abs().idxmax()]
H["brent"] = {"best_lag_days": int(best["lag_days"]), "corr": float(best["corr"])}
findings.append(f"Since July 2025, Hormuz traffic and Brent move most closely at a {int(best['lag_days'])} day lag "
                f"(correlation {best['corr']:+.2f}). This is context: a correlation, not proof that one causes the other.")


# %% 11. Save headlines and findings, and run the checks
(OUT / "headlines.json").write_text(json.dumps(H, indent=2, default=lambda o: None if pd.isna(o) else str(o)), encoding="utf-8")
(OUT / "findings.md").write_text("# Findings\n\n" + f"Data to {LAST:%d %B %Y}. Generated by scripts/04_analysis.py.\n\n"
                                 + "\n".join(f"- {f}" for f in findings) + "\n", encoding="utf-8")
print("\n".join(findings))

assert len(impact) >= 3, "event impact table is short"
assert gap["holdout_mape_pct"].lt(100).all(), "a forecast model is badly off before the event"
assert len(list(CHARTS.glob("*.png"))) >= 9, "a chart is missing"
con.close()
