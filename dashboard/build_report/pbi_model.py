"""Part 1: semantic model (TMDL) for the shipping chokepoints Power BI project."""
import json
import re
import shutil
import uuid
from pathlib import Path

import pandas as pd

PROJ = Path(__file__).resolve().parents[2]
DB = PROJ / "dashboard"
DATA = DB / "data"
N = "shipping_chokepoints"
REP, SEM = DB / f"{N}.Report", DB / f"{N}.SemanticModel"


def w(p, t):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(t, encoding="utf-8", newline="\n")


def wj(p, o):
    w(p, json.dumps(o, indent=2, ensure_ascii=False))


def tag(s):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "shipping/" + s))


TABLES = {
    "fact_chokepoint_daily": "Ships and estimated tonnes per day, chokepoint and vessel type, with the baseline for that day.",
    "fact_port_monthly": "Port calls, import and export tonnes per month, port and vessel type.",
    "dim_date": "One row per day.",
    "dim_month": "One row per month.",
    "dim_chokepoint": "28 chokepoints.",
    "dim_port": "390 ports.",
    "dim_country": "Countries of the ports.",
    "dim_event": "Shock events; study_anchor = 1 marks the three studied.",
    "bridge_event_chokepoint": "Chokepoints each event hit, and the detour.",
    "ref_brent_daily": "Brent oil price, USD a barrel.",
    "recovery_days": "Recovery result per shock and chokepoint.",
    "vessel_type_timing": "Day each ship type left and came back.",
    "rerouting_did": "Difference in differences, Suez to Cape.",
    "forecast_daily": "Actual ships against the no-shock forecast.",
    "forecast_gap": "Ships missing against the forecast.",
    "anomaly_eval": "How fast each alert fired.",
    "country_impact": "Change in port tonnes by country and event.",
    "port_impact": "Change in port tonnes by port and event.",
    "port_clusters": "K-means port groups.",
    "chokepoint_latest": "Latest 28 days against baseline.",
    "event_impact": "Size of each drop.",
    "summary": "One headline per business question.",
}
DATES = {"date", "start_date", "end_date", "month_start", "port_window_start", "port_window_end", "drop_start_date",
         "worst_date", "recovery_date", "last_date", "first_flag_date", "level_alert_date"}
HIDE = {"date_key", "month_key", "event_id", "chokepoint_id", "port_id"}
NOSUM = re.compile(r"key|year|month|latitude|longitude|rank|pct|day|cluster|anchor|is_|iso_week|rate|corr|percentile"
                   r"|share|^km|^log|per_day|typical")

PCT, NUM0, NUM1 = "+0%;-0%;0%", "#,0", "#,0.0"
HIT = ('CALCULATETABLE ( VALUES ( bridge_event_chokepoint[chokepoint_id] ), bridge_event_chokepoint[role] = "hit", '
       'dim_event[study_anchor] = 1 )')
MEASURES = [
    ("Transits", "SUM ( fact_chokepoint_daily[transits] )", NUM0, "Traffic", "Ships passing."),
    ("Baseline Transits", "SUM ( fact_chokepoint_daily[baseline_transits] )", NUM0, "Traffic",
     "Average of 2019 and 2022 for the same calendar days."),
    ("Transits vs Baseline %", "DIVIDE ( [Transits] - [Baseline Transits], [Baseline Transits] )", PCT, "Traffic",
     "How far traffic is above or below normal."),
    ("Days in View", "COUNTROWS ( VALUES ( dim_date[date] ) )", NUM0, "Traffic", "Days in the current filter."),
    ("Ships per Day", "DIVIDE ( [Transits], [Days in View] )", NUM1, "Traffic", "Average ships a day."),
    ("Baseline per Day", "DIVIDE ( [Baseline Transits], [Days in View] )", NUM1, "Traffic", "Normal ships a day."),
    ("Tonnes (Mn)", "SUM ( fact_chokepoint_daily[capacity_tonnes] ) / 1e6", NUM1, "Traffic",
     "Estimated ship capacity, million tonnes."),
    ("Ships vs Baseline", "[Transits] - [Baseline Transits]", "+#,0;-#,0;0", "Traffic", "Ships above or below normal."),
    ("Last Date", "CALCULATE ( MAX ( dim_date[date] ), REMOVEFILTERS () )", "dd mmm yyyy", "Traffic", "Last day in the data."),
    ("Transits vs Baseline % Last 28D",
     "VAR d = [Last Date]\nRETURN\n    CALCULATE ( [Transits vs Baseline %], REMOVEFILTERS ( dim_date ), "
     "dim_date[date] > d - 28, dim_date[date] <= d )", PCT, "Traffic",
     "Latest 28 days against normal, whatever the date slicer says."),
    ("Busy Chokepoint %",
     "IF ( CALCULATE ( [Baseline per Day], REMOVEFILTERS ( dim_date ) ) >= 20, [Transits vs Baseline % Last 28D] )",
     PCT, "Traffic", "Latest 28 days, only chokepoints with 20 or more ships a day in normal times."),
    ("Big Change %",
     "VAR p = [Busy Chokepoint %]\nRETURN\n    IF ( ABS ( p ) >= 0.2, p )", PCT, "Traffic",
     "Busy chokepoints at least 20% away from normal."),
    ("Status Colour",
     'VAR p = [Transits vs Baseline % Last 28D]\nRETURN\n    SWITCH ( TRUE (), p < -0.1, "#D1383D", p > 0.1, "#1B8A6B", "#8A9BA8" )',
     None, "Traffic", "Red when more than 10% below normal, green when more than 10% above."),
    ("Transits vs Baseline % 28D Avg",
     "CALCULATE ( [Transits vs Baseline %], DATESINPERIOD ( dim_date[date], MAX ( dim_date[date] ), -28, DAY ) )",
     PCT, "Traffic", "28 day trailing average against normal."),
    ("Event Start", "CALCULATE ( MIN ( dim_event[start_date] ), dim_event[study_anchor] = 1 )", "dd mmm yyyy", "Events",
     "Start of the selected shock."),
    ("Event Traffic vs Normal %",
     f"VAR s = [Event Start]\nVAR d = MAX ( dim_date[date] )\nVAR hit = {HIT}\nRETURN\n    IF (\n"
     "        d >= s - 60 && d <= s + 365,\n"
     "        CALCULATE ( [Transits vs Baseline % 28D Avg], TREATAS ( hit, dim_chokepoint[chokepoint_id] ) )\n    )",
     PCT, "Events", "Traffic at the chokepoints the selected shock hit, 60 days before to 365 after."),
    ("Worst 28 Days %", "DIVIDE ( MIN ( recovery_days[worst_pct_28d] ), 100 )", PCT, "Events",
     "Lowest 28 day average since the shock."),
    ("Suez Ships per Day", 'CALCULATE ( [Ships per Day], dim_chokepoint[chokepoint_id] = "chokepoint1" )', NUM1, "Rerouting", "Suez Canal."),
    ("Cape Ships per Day", 'CALCULATE ( [Ships per Day], dim_chokepoint[chokepoint_id] = "chokepoint7" )', NUM1, "Rerouting", "Cape of Good Hope."),
    ("Rerouted per Day", "SUM ( rerouting_did[rerouted_ships_per_day] )", NUM0, "Rerouting", "Difference in differences estimate for 2024."),
    ("Rerouted Total", "SUM ( rerouting_did[rerouted_ships_total] )", NUM0, "Rerouting", "Ships rerouted in 2024."),
    ("Extra Ship-Days", "SUM ( rerouting_did[extra_ship_days] )", NUM0, "Rerouting", "At the IMF figure of 10 extra days each."),
    ("Country Change (Mn t)", "DIVIDE ( SUM ( country_impact[change_tonnes] ), 1e6 )", "+#,0.0;-#,0.0;0", "Impact",
     "Port tonnes against the same months of 2019 and 2022."),
    ("Top 10 Country Loss (Mn t)",
     "VAR r = RANKX ( ALLSELECTED ( country_impact[country_name] ), [Country Change (Mn t)],, ASC )\n"
     "RETURN\n    IF ( r <= 10, [Country Change (Mn t)] )", "+#,0.0;-#,0.0;0", "Impact", "The ten countries that lost most."),
    ("Port Change (Mn t)", "DIVIDE ( SUM ( port_impact[change_tonnes] ), 1e6 )", "+#,0.0;-#,0.0;0", "Impact",
     "Port tonnes against the same months of 2019 and 2022."),
    ("Top 10 Port Loss (Mn t)",
     "VAR r = RANKX ( ALLSELECTED ( port_impact[port_name] ), [Port Change (Mn t)],, ASC )\n"
     "RETURN\n    IF ( r <= 10, [Port Change (Mn t)] )", "+#,0.0;-#,0.0;0", "Impact", "The ten ports that lost most."),
    ("How to Read This",
     'SWITCH (\n    SELECTEDVALUE ( dim_event[short_name] ),\n'
     '    "Hormuz", "Clear effect: the biggest losses are Gulf states behind the strait.",\n'
     '    "Red Sea", "Take care: countries moved almost the same way in the Panama window, so these losses do not prove a Red Sea effect.",\n'
     '    "Panama", "Take care: countries moved almost the same way in the Red Sea window, so these losses do not prove a drought effect.",\n'
     '    "Pick one shock."\n)', None, "Impact", "Whether the country losses can be put down to the shock."),
    ("Port Count", "COUNTROWS ( port_clusters )", NUM0, "Impact", "Ports in the group."),
    ("Hormuz Ships per Day", 'CALCULATE ( [Ships per Day], dim_chokepoint[chokepoint_id] = "chokepoint6" )', NUM1, "Hormuz", "Strait of Hormuz."),
    ("Hormuz Ships per Day since 1 Mar",
     "CALCULATE ( [Hormuz Ships per Day], REMOVEFILTERS ( dim_date ), dim_date[date] >= DATE ( 2026, 3, 1 ) )", NUM1,
     "Hormuz", "Average since the conflict began."),
    ("Hormuz Ships per Day 2025",
     "CALCULATE ( [Hormuz Ships per Day], REMOVEFILTERS ( dim_date ), dim_date[year] = 2025 )", NUM1, "Hormuz", "Average in 2025."),
    ("Hormuz vs 2025 %", "DIVIDE ( [Hormuz Ships per Day since 1 Mar], [Hormuz Ships per Day 2025] ) - 1", PCT, "Hormuz",
     "Change against the 2025 average."),
    ("Forecast Ships", "SUM ( forecast_gap[forecast_ships] )", NUM0, "Events", "Ships expected with no shock."),
    ("Actual Ships", "SUM ( forecast_gap[actual_ships] )", NUM0, "Events", "Ships that really passed."),
    ("Days Until Left", "MIN ( vessel_type_timing[left_rel_day] )", "0", "Events",
     "Day after the shock when traffic first stayed 25% below normal for a week."),
    ("Brent (USD)", "AVERAGE ( ref_brent_daily[brent_usd] )", NUM1, "Hormuz", "Average Brent price."),
]
for nm, i in {"Hormuz": 6, "Suez": 1, "Panama": 2, "Cape": 7}.items():
    MEASURES.append((f"{nm} % Last 28D",
                     f'CALCULATE ( [Transits vs Baseline % Last 28D], dim_chokepoint[chokepoint_id] = "chokepoint{i}" )',
                     PCT, "Traffic", f"{nm}, latest 28 days against normal."))
    MEASURES.append((f"{nm} Colour", f'CALCULATE ( [Status Colour], dim_chokepoint[chokepoint_id] = "chokepoint{i}" )',
                     None, "Traffic", f"Card colour for {nm}."))
for nm, i in (("Suez", 1), ("Cape", 7)):
    MEASURES.append((f"{nm} Running vs Baseline",
                     "VAR s = DATE ( 2023, 12, 15 )\nVAR d = MAX ( dim_date[date] )\nRETURN\n    IF (\n        d >= s,\n"
                     "        CALCULATE ( [Ships vs Baseline], REMOVEFILTERS ( dim_date ), dim_date[date] >= s, "
                     f'dim_date[date] <= d, dim_chokepoint[chokepoint_id] = "chokepoint{i}" )\n    )',
                     "+#,0;-#,0;0", "Rerouting", f"{nm}: ships above or below normal, added up since 15 December 2023."))


def build_table(t, desc):
    df = pd.read_csv(DATA / f"{t}.csv", low_memory=False)
    cols, typ = [], []
    for c in df.columns:
        s = df[c]
        if c in DATES:
            dt, m, f = "dateTime", "type date", "dd mmm yyyy"
        elif s.dtype == bool:
            dt, m, f = "boolean", "type logical", None
        elif pd.api.types.is_integer_dtype(s):
            dt, m, f = "int64", "Int64.Type", "0"
        elif pd.api.types.is_float_dtype(s) and not s.isna().all():
            dt, m = "double", "type number"
            f = "0" if re.search(r"_day$|days", c) else "0.0" if re.search(r"pct|per_year|mape", c) else None
        else:
            dt, m, f = "string", "type text", None
        typ.append(f'{{"{c}", {m}}}')
        rows = [f"\tcolumn {c}", f"\t\tdataType: {dt}"]
        if t == "dim_date" and c == "date":
            rows.append("\t\tisKey")
        if c in HIDE:
            rows.append("\t\tisHidden")
        if f:
            rows.append(f"\t\tformatString: {f}")
        rows.append(f"\t\tlineageTag: {tag(t + c)}")
        rows.append("\t\tsummarizeBy: " + ("sum" if dt in ("int64", "double") and not NOSUM.search(c) else "none"))
        rows.append(f"\t\tsourceColumn: {c}")
        cols.append("\n".join(rows))
    extra, last = "", "Typed"
    if t == "dim_date":
        cols.append(f"\tcolumn month_start\n\t\tdataType: dateTime\n\t\tformatString: mmm yyyy\n"
                    f"\t\tlineageTag: {tag('dd_ms')}\n\t\tsummarizeBy: none\n\t\tsourceColumn: month_start")
        extra, last = ',\n    WithMonth = Table.AddColumn(Typed, "month_start", each Date.StartOfMonth([date]), type date)', "WithMonth"
    if "vessel_type" in df.columns:
        cols.append(f"\tcolumn 'Ship type'\n\t\tdataType: string\n\t\tlineageTag: {tag(t + 'st')}\n"
                    "\t\tsummarizeBy: none\n\t\tsourceColumn: Ship type")
        extra, last = (',\n    Named = Table.AddColumn(Typed, "Ship type", each Record.FieldOrDefault([container="Container", '
                       'dry_bulk="Dry bulk", general_cargo="General cargo", roro="Car carriers", tanker="Tanker"], '
                       '[vessel_type], [vessel_type]), type text)'), "Named"
    if t == "recovery_days":
        cols.append(f"\tcolumn Result\n\t\tdataType: string\n\t\tlineageTag: {tag('rd_res')}\n\t\tsummarizeBy: none\n\t\tsourceColumn: Result")
        extra, last = (',\n    WithResult = Table.AddColumn(Typed, "Result", each if Text.StartsWith([status], "not recovered") then '
                       '"Not recovered" else if Text.Contains([status], "below again") then "Yes, now low again" else [status], type text)'), "WithResult"
    names = ", ".join(f'"{c}"' for c in df.columns)
    src = (f'let\n    Source = Csv.Document(File.Contents(ProjectFolder & "\\dashboard\\data\\{t}.csv"), '
           '[Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),\n'
           "    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars=true]),\n"
           f'    Blanks = Table.ReplaceValue(Promoted, "", null, Replacer.ReplaceValue, {{{names}}}),\n'
           f'    Typed = Table.TransformColumnTypes(Blanks, {{{", ".join(typ)}}}, "en-US")' + extra + f"\nin\n    {last}")
    src = "\n".join("\t\t\t\t" + line for line in src.split("\n"))
    head = f"/// {desc}\ntable {t}\n\tlineageTag: {tag(t)}\n" + ("\tdataCategory: Time\n" if t == "dim_date" else "")
    w(SEM / f"definition/tables/{t}.tmdl",
      head + "\n" + "\n\n".join(cols) + f"\n\n\tpartition {t} = m\n\t\tmode: import\n\t\tsource =\n{src}\n")


def build_model():
    if (SEM / "definition").exists():
        shutil.rmtree(SEM / "definition")
    for t, d in TABLES.items():
        build_table(t, d)
    out = [f"/// All report measures, in display folders.\ntable _Measures\n\tlineageTag: {tag('_M')}\n"]
    for n, e, f, folder, d in MEASURES:
        ex = " " + e if "\n" not in e else "\n" + "\n".join("\t\t\t" + x for x in e.split("\n"))
        out.append(f"\t/// {d}\n\tmeasure '{n}' ={ex}\n" + (f"\t\tformatString: {f}\n" if f else "")
                   + f"\t\tdisplayFolder: {folder}\n\t\tlineageTag: {tag('m' + n)}\n")
    out.append(f"\tcolumn x\n\t\tdataType: int64\n\t\tisHidden\n\t\tformatString: 0\n\t\tlineageTag: {tag('mx')}\n"
               "\t\tsummarizeBy: none\n\t\tisNameInferred\n\t\tsourceColumn: [x]\n\n"
               '\tpartition _Measures = calculated\n\t\tmode: import\n\t\tsource = ROW ( "x", 0 )\n')
    w(SEM / "definition/tables/_Measures.tmdl", "\n".join(out))
    rel = [("fact_chokepoint_daily", "date_key", "dim_date"), ("fact_chokepoint_daily", "chokepoint_id", "dim_chokepoint"),
           ("fact_port_monthly", "month_key", "dim_month"), ("fact_port_monthly", "port_id", "dim_port"),
           ("dim_port", "country_iso3", "dim_country"), ("bridge_event_chokepoint", "event_id", "dim_event"),
           ("bridge_event_chokepoint", "chokepoint_id", "dim_chokepoint"), ("port_clusters", "port_id", "dim_port"),
           ("ref_brent_daily", "date_key", "dim_date")]
    rel += [(x, "event_id", "dim_event") for x in ("recovery_days", "vessel_type_timing", "forecast_daily", "forecast_gap",
                                                  "anomaly_eval", "country_impact", "port_impact", "event_impact")]
    w(SEM / "definition/relationships.tmdl",
      "\n".join(f"relationship {a}_{c}\n\tfromColumn: {a}.{c}\n\ttoColumn: {b}.{c}\n" for a, c, b in rel))
    w(SEM / "definition/database.tmdl", "/// Shipping chokepoints semantic model\ndatabase\n\tcompatibilityLevel: 1606\n")
    folder = str(PROJ).replace("/", "\\")
    w(SEM / "definition/expressions.tmdl",
      "/// Root folder of the project. Change this (Transform data > Edit parameters) if you move the project.\n"
      f'expression ProjectFolder = "{folder}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n'
      f"\tlineageTag: {tag('pf')}\n")
    w(SEM / "definition/model.tmdl",
      f"model {N}\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tsourceQueryCulture: en-US\n"
      "\tdataAccessOptions\n\t\tlegacyRedirects\n\t\treturnErrorValuesAsNull\n\n"
      "annotation __PBI_TimeIntelligenceEnabled = 0\n\n" + "\n".join(f"ref table {t}" for t in [*TABLES, "_Measures"]) + "\n")
    wj(SEM / ".platform", platform("SemanticModel"))
    wj(SEM / "definition.pbism", {"version": "4.2", "settings": {}})


def platform(kind):
    return {"$schema": "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json",
            "metadata": {"type": kind, "displayName": N}, "config": {"version": "2.0", "logicalId": tag(kind)}}
