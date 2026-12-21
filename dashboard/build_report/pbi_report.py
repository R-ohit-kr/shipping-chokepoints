"""Part 2: report pages (PBIR). Run this file: it builds the model first, then the report."""
import shutil
import sys

from pbi_model import DB, MEASURES, N, REP, build_model, platform, wj

SCH = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/"
# Every colour has one meaning on every page: red = loss, green = gain, grey = normal,
# blue = Suez, amber = the Cape detour.
RED, BLUE, GREY, AMBER, INK, MUTED = "#D1383D", "#1F6FB5", "#8A9BA8", "#E8920C", "#0B2A3C", "#4F6675"
GREEN, PURPLE, TEAL, NAVY, WHITE = "#1B8A6B", "#7A4FB5", "#1496A6", "#0B2A3C", "#FFFFFF"
SHIPS = {"Container": BLUE, "Tanker": INK, "Dry bulk": "#B7791F", "General cargo": TEAL, "Car carriers": "#C2468E"}
POINTS = {"Suez Canal": BLUE, "Cape of Good Hope": AMBER, "Strait of Hormuz": RED, "Bab el-Mandeb Strait": PURPLE,
          "Panama Canal": TEAL}
GROUPS = {"Near a hit chokepoint": INK, "Gained traffic": GREEN, "Little change": "#B4C0C8"}


def L(v):
    return {"expr": {"Literal": {"Value": v}}}


def q(s):
    return "'" + s.replace("'", "''") + "'"


def colour(c):
    return {"solid": {"color": L(q(c))}}


def F(x):
    e, p = x.split(".", 1)
    return {"Measure" if e == "_Measures" else "Column": {"Expression": {"SourceRef": {"Entity": e}}, "Property": p}}


def P(x, name=None, active=False):
    d = {"field": F(x), "queryRef": x}
    if name:
        d["displayName"] = name
    if active:
        d["active"] = True
    return d


def avg(x, name):
    """Average of a column: scatter axes need one number per point."""
    return {"field": {"Aggregation": {"Expression": F(x), "Function": 1}}, "queryRef": f"Average({x})", "displayName": name}


def flt(name, field, vals):
    e, p = field.split(".", 1)
    return {"name": name, "field": F(field), "type": "Categorical", "howCreated": "User",
            "filter": {"Version": 2, "From": [{"Name": "t", "Entity": e, "Type": 0}],
                       "Where": [{"Condition": {"In": {
                           "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "t"}}, "Property": p}}],
                           "Values": [[{"Literal": {"Value": v}}] for v in vals]}}}]}}


def by_value(field, colours):
    """Fixed colour for each value of a legend field."""
    return [{"properties": {"fill": colour(c)},
             "selector": {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0, "Left": F(field),
                                                                "Right": {"Literal": {"Value": q(v)}}}}}]}}
            for v, c in colours.items()]


pages, cur = [], None


def vis(n, kind, box, state=None, objects=None, vco=None, sort=None, title=None, filters=None):
    x, y, wd, h = box
    cur["n"] += 1
    z, nm = cur["n"] * 1000, f"p{cur['i']}{n}"
    v = {"visualType": kind}
    if state:
        v["query"] = {"queryState": {k: {"projections": p} for k, p in state.items()}}
        if sort:
            v["query"]["sortDefinition"] = {"sort": [{"field": F(sort[0]), "direction": sort[1]}]}
    if objects:
        v["objects"] = objects
    props = {"text": L(q(title)), "show": L("true"), "fontSize": L("12D")} if title else {"show": L("false")}
    v["visualContainerObjects"] = vco or {"title": [{"properties": props}]}
    v["drillFilterOtherVisuals"] = True
    o = {"$schema": SCH + "visualContainer/2.16.0/schema.json", "name": nm,
         "position": {"x": x, "y": y, "z": z, "height": h, "width": wd, "tabOrder": z}, "visual": v}
    if filters:
        o["filterConfig"] = {"filters": filters}
    wj(REP / f"definition/pages/{cur['id']}/visuals/{nm}/visual.json", o)


def text(n, box, txt, size, c, bold=False):
    style = {"color": c, "fontFamily": "Segoe UI", "fontSize": size, **({"fontWeight": "bold"} if bold else {})}
    off = [{"properties": {"show": L("false")}}]
    vis(n, "textbox", box, None, {"general": [{"properties": {"paragraphs": [{"textRuns": [{"value": txt, "textStyle": style}]}]}}]},
        {"background": off, "border": off,
         "padding": [{"properties": {k: L("0D") for k in ("left", "right", "bottom", "top")}}]})


def page(name, title, insight):
    global cur
    i = len(pages) + 1
    cur = {"id": f"c4d5e6f7a8b90000000{i}", "i": i, "n": 0}
    pages.append(cur)
    wj(REP / f"definition/pages/{cur['id']}/page.json",
       {"$schema": SCH + "page/2.2.0/schema.json", "name": cur["id"], "displayName": name,
        "displayOption": "FitToPage", "height": 720, "width": 1280})
    vis("band", "textbox", (0, 0, 1280, 74), None,
        {"general": [{"properties": {"paragraphs": [{"textRuns": [{"value": " "}]}]}}]},
        {"background": [{"properties": {"show": L("true"), "color": colour(NAVY), "transparency": L("0D")}}],
         "border": [{"properties": {"show": L("false")}}]})
    text("title", (20, 6, 610, 32), title, "16pt", WHITE, True)
    text("insight", (20, 33, 610, 41), insight, "9pt", "#C9DAE4")
    text("source", (16, 700, 1100, 18), "Sources: UN Global Platform; IMF PortWatch (portwatch.imf.org). "
         "Normal = average of 2019 and 2022. Data to 13 December 2026.", "8pt", MUTED)
    off = [{"properties": {"show": L("false")}}]
    vis("nav", "pageNavigator", (648, 14, 616, 44), None, {"text": [{"properties": {"fontSize": L("9D")}}]},
        {"background": off, "title": off, "border": off})


def card(n, box, m, label, c=INK, size="22D", lab=True):
    vis(n, "card", box, {"Values": [P("_Measures." + m, label)]},
        {"categoryLabels": [{"properties": {"color": colour(MUTED), "fontSize": L("10D"), "show": L("true" if lab else "false")}}],
         "labels": [{"properties": {"color": colour(c) if c.startswith("#") else {"solid": {"color": {"expr": F("_Measures." + c)}}}, "labelDisplayUnits": L("1D"), "fontSize": L(size)}}],
         "wordWrap": [{"properties": {"show": L("true")}}]})


def line(n, box, axis, series, title, legend=None, filters=None, zero=False, kind="lineChart", colours=None, top=None):
    ms = ["_Measures." + s[0] for s in series]
    st = {"Category": [P(axis, active=True)], "Y": [P(m, s[1]) for m, s in zip(ms, series)]}
    if legend:
        st["Series"] = [P(legend)]
    vprops = {"showAxisTitle": L("false"), "labelDisplayUnits": L("1D"), **({"start": L("0D")} if zero else {}), **({"end": L(f"{top}D")} if top else {})}
    ob = {"legend": [{"properties": {"position": L("'Top'"), "show": L("true" if len(series) > 1 or legend else "false"),
                                     "showTitle": L("false")}}],
          "categoryAxis": [{"properties": {"showAxisTitle": L("false")}}], "valueAxis": [{"properties": vprops}]}
    if not legend:
        ob["dataPoint"] = [{"properties": {"fill": colour(s[2])}, "selector": {"metadata": m}} for m, s in zip(ms, series)]
    if colours:
        ob["dataPoint"] = by_value(legend, colours)
    ob["lineStyles"] = [{"properties": {"strokeWidth": L("2L")}}]
    vis(n, kind, box, st, ob, sort=(axis, "Ascending"), title=title, filters=filters)


def bar(n, box, cat, m, title, c=None, order="Ascending"):
    fill = ({"properties": {"fill": colour(c)}} if c else
            {"properties": {"fill": {"solid": {"color": {"expr": F("_Measures.Status Colour")}}}},
             "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}})
    vis(n, "clusteredBarChart", box, {"Category": [P(cat, active=True)], "Y": [P("_Measures." + m)]},
        {"dataPoint": [fill], "labels": [{"properties": {"show": L("true"), "labelDisplayUnits": L("1D"), "color": colour(INK)}}],
         "valueAxis": [{"properties": {"show": L("false")}}],
         "categoryAxis": [{"properties": {"showAxisTitle": L("false"), "maxMarginFactor": L("40L")}}]},
        sort=("_Measures." + m, order), title=title)


def table(n, box, cols, title, sort=None):
    vis(n, "tableEx", box, {"Values": [P(a, b) for a, b in cols]}, {"total": [{"properties": {"totals": L("false")}}]},
        sort=sort, title=title)


def grouped(n, box, kind, cat, series, title, legend=None, colours=None, sort=None, filters=None):
    """Bar or column chart with two measures, or one measure split by a legend."""
    ms = ["_Measures." + s[0] for s in series]
    st = {"Category": [P(cat, active=True)], "Y": [P(m, s[1]) for m, s in zip(ms, series)]}
    if legend:
        st["Series"] = [P(legend)]
    dp = by_value(legend, colours) if legend else [
        {"properties": {"fill": colour(s[2])}, "selector": {"metadata": m}} for m, s in zip(ms, series)]
    vis(n, kind, box, st,
        {"dataPoint": dp, "legend": [{"properties": {"show": L("true"), "position": L("'Top'"), "showTitle": L("false")}}],
         "labels": [{"properties": {"show": L("true"), "labelDisplayUnits": L("1D"), "color": colour(INK)}}],
         "valueAxis": [{"properties": {"show": L("false"), "gridlineShow": L("false")}}],
         "categoryAxis": [{"properties": {"showAxisTitle": L("false")}}]}, sort=sort, title=title, filters=filters)


def slicer(n, box, f, head, default=None, filters=None):
    one = default is not None
    ob = {"selection": [{"properties": {"strictSingleSelect": L("true" if one else "false"),
                                        "selectAllCheckboxEnabled": L("false" if one else "true")}}],
          "data": [{"properties": {"mode": L("'Dropdown'")}}], "header": [{"properties": {"text": L(q(head)), "show": L("true")}}]}
    if one:
        ob["general"] = [{"properties": {"filter": {"filter": flt("x", f, [q(default)])["filter"]}}}]
    vis(n, "slicer", box, {"Values": [P(f, active=True)]}, ob, filters=filters)


def theme():
    """The report theme ("Shipping Light") is kept in the repo; build_report() leaves it in place.
    To change colours, edit that JSON file directly."""
    dest = REP / "StaticResources/RegisteredResources/shipping_theme.json"
    if not dest.exists():
        sys.exit(f"Theme file missing: {dest}. Restore it from the repository before building the report.")


def build_pages():
    anchor = [flt("anchor", "dim_event.study_anchor", ["1L"])]
    recent = [flt("yr", "dim_date.year", ["2025L", "2026L"])]
    since23 = [flt("yr", "dim_date.year", ["2023L", "2024L", "2025L", "2026L"])]

    page("World overview", "When the sea lanes close",
         "Hormuz is still almost empty and Suez is well below normal, while the Cape of Good Hope carries far more ships than usual.")
    routes = [("Hormuz", "Strait of Hormuz"), ("Suez", "Suez Canal"), ("Panama", "Panama Canal"), ("Cape", "Cape of Good Hope")]
    for i, (m, nm) in enumerate(routes):
        card(f"k{i}", (16 + i * 315, 82, 303, 84), f"{m} % Last 28D", f"{nm}, latest 28 days vs normal", f"{m} Colour")
        line(f"r{i}", (16 + i % 2 * 388, 176 + i // 2 * 264, 376, 252), "dim_date.month_start", [("Ships per Day", "Ships a day", POINTS[nm])],
             f"{nm}: ships a day", filters=[flt("one", "dim_chokepoint.chokepoint_name", [q(nm)])], zero=True,
             kind="areaChart", top=110)
    bar("busy", (792, 176, 472, 516), "dim_chokepoint.chokepoint_name", "Big Change %",
        "Busy routes 20% or more away from normal")

    page("Event explorer", "How each shock unfolded",
         "Pick a shock. Traffic is a 28 day average against normal, from 60 days before the shock to a year after.")
    slicer("ev", (16, 82, 240, 84), "dim_event.short_name", "Shock", "Red Sea", anchor)
    card("start", (268, 82, 240, 84), "Event Start", "Shock began")
    card("worst", (520, 82, 240, 84), "Worst 28 Days %", "Worst 28 day average", RED)
    line("types", (16, 176, 744, 516), "dim_date.date", [("Event Traffic vs Normal %", None, BLUE)],
         "Traffic vs normal at the chokepoints hit, by ship type", "fact_chokepoint_daily.Ship type", colours=SHIPS)
    table("rec", (772, 82, 492, 210),
          [("recovery_days.chokepoint_name", "Chokepoint"), ("recovery_days.worst_pct_28d", "Worst %"),
           ("recovery_days.latest_pct_28d", "Now %"), ("recovery_days.recovery_days", "Days"), ("recovery_days.Result", "Recovered?")],
          "Did it recover?")
    grouped("tim", (772, 304, 492, 388), "clusteredBarChart", "vessel_type_timing.Ship type",
            [("Days Until Left", "Days", BLUE)], "Days until each ship type left (shorter = left sooner)",
            "vessel_type_timing.chokepoint", POINTS, ("_Measures.Days Until Left", "Ascending"))

    page("Rerouting", "Suez traffic moved to the Cape",
         "In 2024 about 32 ships a day went round Africa instead. Extra ship-days use the IMF figure of 10 days each, an assumption.")
    card("a", (16, 82, 408, 84), "Rerouted per Day", "Ships rerouted a day, 2024", AMBER)
    card("b", (436, 82, 408, 84), "Rerouted Total", "Ships rerouted in 2024", AMBER)
    card("c", (856, 82, 408, 84), "Extra Ship-Days", "Extra ship-days in 2024", RED)
    line("s", (16, 176, 1248, 252), "dim_date.month_start",
         [("Suez Ships per Day", "Suez Canal", BLUE), ("Cape Ships per Day", "Cape of Good Hope", AMBER)],
         "Ships a day, monthly average", filters=since23, zero=True)
    line("r", (16, 440, 1248, 252), "dim_date.month_start",
         [("Suez Running vs Baseline", "Suez Canal", BLUE), ("Cape Running vs Baseline", "Cape of Good Hope", AMBER)],
         "Ships above or below normal, added up since 15 December 2023", filters=since23, kind="areaChart")

    page("Country impact", "Who lost port trade?",
         "Import plus export tonnes in the shock window against the same months of 2019 and 2022. Tonnes are estimates.")
    slicer("ev", (16, 82, 240, 84), "dim_event.short_name", "Shock", "Hormuz", anchor)
    card("read", (268, 82, 996, 84), "How to Read This", "How to read this", size="12D", lab=False)
    bar("c", (16, 176, 440, 516), "country_impact.country_name", "Top 10 Country Loss (Mn t)",
        "Countries that lost most, million tonnes", RED)
    bar("p", (468, 176, 396, 516), "port_impact.port_name", "Top 10 Port Loss (Mn t)", "Ports that lost most, million tonnes", RED)
    hide = {"show": L("false")}
    vis("map", "scatterChart", (876, 176, 388, 330),
        {"Category": [P("port_clusters.port_name")], "Series": [P("port_clusters.cluster_name")],
         "X": [avg("port_clusters.longitude", "Longitude")], "Y": [avg("port_clusters.latitude", "Latitude")]},
        {"dataPoint": by_value("port_clusters.cluster_name", GROUPS),
         "legend": [{"properties": {"show": L("true"), "position": L("'Top'"), "showTitle": L("false")}}],
         "categoryAxis": [{"properties": {**hide, "showAxisTitle": L("false")}}], "valueAxis": [{"properties": {**hide, "showAxisTitle": L("false"), "gridlineShow": L("false")}}]},
        title="Port groups by location (K-means)")
    bar("g", (876, 518, 388, 174), "port_clusters.cluster_name", "Port Count", "Ports in each group", TEAL, "Descending")

    page("Hormuz now", "Hormuz 2026: still closed in practice",
         "Counts may be a little low: ships can switch off tracking, and GPS jamming is reported. Brent is context, not proof of cause.")
    card("a", (16, 82, 240, 84), "Hormuz Ships per Day 2025", "Ships a day in 2025")
    card("b", (268, 82, 240, 84), "Hormuz Ships per Day since 1 Mar", "Ships a day since 1 March 2026", RED)
    card("c", (520, 82, 240, 84), "Hormuz vs 2025 %", "Change against 2025", RED)
    line("h", (16, 176, 744, 252), "dim_date.date", [("Hormuz Ships per Day", "Ships a day", RED)],
         "Ships a day through the Strait of Hormuz", filters=recent, zero=True, kind="areaChart")
    line("o", (16, 440, 744, 252), "dim_date.date", [("Brent (USD)", "Brent", INK)], "Brent oil price, USD a barrel", filters=recent)
    table("al", (772, 82, 492, 224),
          [("anomaly_eval.chokepoint", "Chokepoint"), ("anomaly_eval.level_alert_days_after_start", "Level rule"),
           ("anomaly_eval.days_after_start", "STL flag"),
           ("anomaly_eval.false_level_alerts_per_year_here", "False (level)"),
           ("anomaly_eval.false_flags_per_year_here", "False (STL)")],
          "Day each alarm fired (blank = missed), false alarms a year")
    grouped("gap", (772, 318, 492, 374), "clusteredColumnChart", "forecast_gap.chokepoint",
            [("Forecast Ships", "Expected with no shock", GREY), ("Actual Ships", "Actual", RED)],
            "Ships expected vs actual after each shock (up to a year)", sort=("_Measures.Forecast Ships", "Descending"))


def build_report():
    if (REP / "definition").exists():
        shutil.rmtree(REP / "definition")
    theme()
    build_pages()
    wj(REP / ".platform", platform("Report"))
    wj(REP / "definition.pbir", {"version": "4.0", "datasetReference": {"byPath": {"path": f"../{N}.SemanticModel"}}})
    wj(DB / f"{N}.pbip", {"version": "1.0", "artifacts": [{"report": {"path": f"{N}.Report"}}],
                          "settings": {"enableAutoRecovery": True}})
    wj(REP / "definition/version.json", {"$schema": SCH + "versionMetadata/1.0.0/schema.json", "version": "2.0.0"})
    res = "shipping_theme.json"
    wj(REP / "definition/report.json",
       {"$schema": SCH + "report/3.5.0/schema.json",
        "themeCollection": {"customTheme": {"name": res, "type": "RegisteredResources",
                                            "reportVersionAtImport": {"visual": "1.8.97", "report": "2.0.97", "page": "1.3.97"}}},
        "objects": {"outspacePane": [{"properties": {"expanded": L("false")}}]},
        "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources",
                              "items": [{"name": res, "path": res, "type": "BaseTheme"}]}],
        "settings": {"useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
                     "defaultDrillFilterOtherVisuals": True, "useEnhancedTooltips": False}})
    wj(REP / "definition/pages/pages.json",
       {"$schema": SCH + "pagesMetadata/1.1.0/schema.json", "pageOrder": [p["id"] for p in pages], "activePageName": pages[int(sys.argv[1]) - 1 if len(sys.argv) > 1 else 0]["id"]})


build_model()
build_report()
print(len(pages), "pages,", len(list(REP.rglob("visual.json"))), "visuals,", len(MEASURES), "measures")
