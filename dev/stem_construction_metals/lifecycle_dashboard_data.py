"""Compress the scheduled RELICS results into a local pivot dashboard."""

from html import escape
import json
from os.path import relpath
from pathlib import Path

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
DEFAULT_SCORES = HERE.parents[1] / "results/stem_construction_metals/maintenance/lifecycle/scores/SPS1_bas0_linear"
PHASES = ("construction", "maintenance", "end_of_life")
ANNUAL_KEYS = ["event_year", "phase", "method_family", "indicator", "unit"]
HIDDEN_INDICATORS = {"Copper, primary", "Copper, secondary"}
DISPLAY_MINIMUM_KG = 1


def payload(scores_dir, output_dir, group_labels):
    manifest = json.loads((scores_dir / "validation.json").read_text())
    methods = json.loads((scores_dir / "method_registry.json").read_text())
    methods = [entry for entry in methods if entry["indicator"] not in HIDDEN_INDICATORS]
    indicators = [entry["indicator"] for entry in methods]
    result_columns = [f"scheduled_kg | {name}" for name in indicators]
    events = pd.read_csv(scores_dir / "event_scheduled_scores_wide.csv.gz", usecols=[
        "scenario", "stem_variable", "equipment", "event_year", "phase", "case_id", "construction_bundles", *result_columns])
    if set(events.scenario) != {manifest["scenario"]} or len(events) != manifest["event_groups"]:
        raise ValueError("The dashboard input and validation manifest disagree")
    events["event_year"] = events.event_year.fillna(0).astype(int)
    widths = ("event_year", "stem_variable", "phase", "case_id")
    keys = events[["stem_variable", "equipment"]].drop_duplicates().sort_values("stem_variable")
    if keys.stem_variable.duplicated().any():
        raise ValueError("A technology has more than one construction bundle definition")
    assets = []
    for variable, equipment in keys.itertuples(index=False, name=None):
        family, _, leaf = variable.partition("|")
        assets.append({"group": group_labels[family], "label": leaf.replace("|", " › "), "equipment": equipment})
    cases = sorted(events.case_id.unique())
    numeric = ["construction_bundles", *result_columns]
    pivot = events.groupby(list(widths), sort=True)[numeric].sum().reset_index()
    if not np.isfinite(pivot[numeric].to_numpy()).all():
        raise ValueError("Nonfinite dashboard values")
    np.testing.assert_allclose(pivot[result_columns].sum(), events[result_columns].sum(), rtol=1e-10, atol=1e-14)
    pivot["stem_variable"] = pivot.stem_variable.map(dict(zip(keys.stem_variable, range(len(keys)), strict=True)))
    pivot["phase"] = pivot.phase.map(dict(zip(PHASES, range(len(PHASES)), strict=True)))
    pivot["case_id"] = pivot.case_id.map(dict(zip(cases, range(len(cases)), strict=True)))
    rows = [[int(year), int(asset), int(phase), int(case), *[float(f"{amount:.12g}") for amount in values]]
            for year, asset, phase, case, *values in pivot.itertuples(index=False, name=None)]
    return {"scenario": manifest["scenario"].split("_", 1)[0],
            "years": [manifest["first_event_year"], manifest["last_event_year"]],
            "scoreTiming": manifest.get("score_timing", "ledger edition"),
            "indicators": [{"name": entry["indicator"], "family": entry["method_family"]} for entry in methods],
            "assets": assets, "cases": cases, "rows": rows,
            "downloads": {name: Path(relpath(scores_dir / name, output_dir)).as_posix() for name in (
                "event_scores.parquet", "event_per_bundle_scores_wide.csv.gz", "event_scheduled_scores_wide.csv.gz")}}


def navigation(active, comparing, sensitivities=False):
    links = [("capacity", "index.html", "Capacity additions")]
    if comparing:
        links.append(("comparison", "lifecycle_comparison.html", "Compare lifecycle scores"))
    links.append(("detail", "lifecycle_scores.html", "Detailed pivot" if comparing else "RELICS lifecycle scores"))
    if sensitivities:
        links.append(("sensitivity", "component_sensitivities.html", "Component sensitivities"))
    return '<nav class="views" aria-label="Dashboard views">' + "".join(
        f'<a href="{path}"' + (' aria-current="page"' if key == active else '') + f'>{label}</a>'
        for key, path, label in links
    ) + "</nav>"


def render(data, template_name, output, styles, plotly, active, comparing, sensitivities=False):
    template = (HERE / template_name).read_text(encoding="utf-8")
    page = template.replace("__SHARED_STYLE__", styles).replace("__PLOTLY__", plotly)
    data = {**data, "displayMinimumKg": DISPLAY_MINIMUM_KG}
    page = page.replace("__LIFECYCLE_DATA__", json.dumps(data, separators=(",", ":"), ensure_ascii=False,
                                                   allow_nan=False).replace("<", "\\u003c"))
    page = page.replace("__ANNUAL_SCORES__", escape(data["downloads"]["annual_phase_totals.csv"], quote=True))
    output.write_text(page.replace("__SCORE_NAV__", navigation(active, comparing, sensitivities)), encoding="utf-8")


def comparison_rows(data, groups, annual):
    indicators = [entry["name"] for entry in data["indicators"]]
    frame = pd.DataFrame(data["rows"], columns=["year", "asset", "phase", "case", "bundles", *indicators])
    assets = [groups.index(row["group"]) for row in data["assets"]]
    frame["sector"] = frame.asset.map(dict(enumerate(assets)))
    totals = frame.groupby(["year", "phase", "sector"], sort=True)[indicators].sum()
    dated = totals.loc[totals.index.get_level_values("year") > 0]
    table = dated.groupby(level=["year", "phase"]).sum().stack().sort_index()
    phases = annual.phase.map(dict(zip(PHASES, range(len(PHASES)), strict=True)))
    reference = annual.assign(phase=phases).set_index(
        ["event_year", "phase", "indicator"]).scheduled_score_kg.sort_index()
    if list(table.index) != list(reference.index):
        raise ValueError(f"Comparison table and annual scores cover different cells for {data['scenario']}")
    magnitude = dated.abs().groupby(level=["year", "phase"]).sum().stack().sort_index()
    if np.any(np.abs(table.to_numpy() - reference.to_numpy()) > 1e-10 * magnitude.to_numpy() + 1e-15):
        raise ValueError(f"Comparison table disagrees with annual scores for {data['scenario']}")
    return [[int(year), int(phase), int(sector), *[float(f"{amount:.12g}") for amount in values]]
            for year, phase, sector, *values in totals.reset_index().itertuples(index=False, name=None)]


def write_dashboards(score_dirs, output_dir, group_labels, styles, plotly, sensitivities=False):
    score_dirs = [path.resolve() for path in score_dirs]
    scenarios = [json.loads((path / "validation.json").read_text())["scenario"].split("_", 1)[0]
                 for path in score_dirs]
    if len(scenarios) != len(set(scenarios)):
        raise ValueError("The dashboard requires one score result per scenario")
    views = [{"name": name, "url": "lifecycle_scores.html" if index == 0 else f"lifecycle_scores_{name.lower()}.html"}
             for index, name in enumerate(scenarios)]
    comparing = len(views) > 1
    groups = list(dict.fromkeys(group_labels.values()))
    combined_rows, annual = [], []
    first_years, last_years, timings = [], [], set()
    indicators = None
    for path, view in zip(score_dirs, views, strict=True):
        data = payload(path, output_dir.resolve(), group_labels)
        data["scenarioViews"] = views
        filename = f"lifecycle_annual_{view['name'].lower()}.csv"
        annual_scores = pd.read_csv(path / "annual_phase_totals.csv")
        annual_scores = annual_scores.loc[~annual_scores.indicator.isin(HIDDEN_INDICATORS)]
        annual_scores.to_csv(output_dir / filename, index=False)
        data["downloads"]["annual_phase_totals.csv"] = filename
        render(data, "lifecycle_dashboard.html", output_dir / view["url"], styles, plotly, "detail", comparing, sensitivities)
        if comparing:
            if indicators is not None and data["indicators"] != indicators:
                raise ValueError("Scenario results use different sets of Edges methods")
            indicators = data["indicators"]
            timings.add(data["scoreTiming"])
            first_years.append(data["years"][0])
            last_years.append(data["years"][1])
            combined_rows.append(comparison_rows(data, groups, annual_scores))
            annual.append(annual_scores.assign(scenario=view["name"]))
    if comparing:
        if len(timings) != 1:
            raise ValueError("Scenario results mix different score timing approaches")
        filename = "lifecycle_annual_comparison.csv"
        pd.concat(annual, ignore_index=True)[["scenario", *ANNUAL_KEYS, "scheduled_score_kg"]].to_csv(output_dir / filename, index=False)
        data = {"scenarioViews": views, "groups": groups, "indicators": indicators,
                "years": [min(first_years), max(last_years)], "scoreTiming": timings.pop(),
                "scenarioRows": combined_rows, "downloads": {"annual_phase_totals.csv": filename}}
        render(data, "lifecycle_comparison.html", output_dir / "lifecycle_comparison.html", styles, plotly, "comparison", True, sensitivities)
    return comparing
