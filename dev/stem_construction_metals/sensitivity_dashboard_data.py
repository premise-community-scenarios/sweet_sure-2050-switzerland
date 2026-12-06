"""Package verified component sensitivity scores into the offline dashboard."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from .lifecycle_dashboard_data import render
else:
    from lifecycle_dashboard_data import render


DEFAULT_RESULTS = Path(__file__).resolve().parents[2] / "results/stem_construction_metals/maintenance/lifecycle/component_sensitivities"


def write_sensitivity_dashboard(output_dir, scenarios, styles, plotly):
    folders = [DEFAULT_RESULTS / scenario for scenario in scenarios]
    if not all((path / "validation.json").is_file() for path in folders):
        return False
    cases = json.loads((folders[0] / "validation.json").read_text())["cases"]
    groups = {"construction": folders}
    treatment = [path / "pv_module_treatment" for path in folders]
    if all((path / "validation.json").is_file() for path in treatment):
        groups["pv_module_treatment"] = treatment
    frames = []
    for scope, paths in groups.items():
        expected = cases if scope == "construction" else [case for case in cases if "module_waste" in case]
        for scenario, path in zip(scenarios, paths, strict=True):
            report = json.loads((path / "validation.json").read_text())
            checked = report.get("reference_reconciled", report.get("original_construction_reconciled"))
            if report["scenario"] != scenario or report["cases"] != expected or not checked or report["score_scope"] != scope:
                raise ValueError(f"Inconsistent validated sensitivities in {path}")
            frame = pd.read_csv(path / "annual_scores.csv")
            if len(frame) != report["annual_scores"] or set(frame.scenario) != {scenario}:
                raise ValueError(f"Unexpected sensitivity result coverage in {path}")
            frames.append(frame.assign(scope=scope))
    annual = pd.concat(frames, ignore_index=True)
    if annual.duplicated(["scenario", "case", "scope", "event_year", "family", "indicator"]).any():
        raise ValueError("Duplicate sensitivity dashboard cells")
    np.testing.assert_allclose(annual.alternative_kg, annual.baseline_kg + annual.delta_kg, rtol=1e-12, atol=1e-11)
    filename = "component_sensitivity_annual_scores.csv"
    annual.to_csv(output_dir / filename, index=False)
    # Index the two arrays by scenario and year for each selected metric.
    data = {}
    for (case, scope, family, indicator), group in annual.groupby(["case", "scope", "family", "indicator"], sort=False):
        rows = [[scenarios.index(scenario), int(year), float(baseline), float(delta)]
                for scenario, year, baseline, delta in group[
                    ["scenario", "event_year", "baseline_kg", "delta_kg"]].itertuples(index=False, name=None)]
        data.setdefault(case, {}).setdefault(scope, {}).setdefault(family, {})[indicator] = rows
    years = {scope: [int(group.event_year.min()), int(group.event_year.max())]
             for scope, group in annual.groupby("scope")}
    render({"cases": cases, "scenarios": [scenario.split("_", 1)[0] for scenario in scenarios],
            "years": years, "scores": data,
            "downloads": {"annual_phase_totals.csv": filename}},
           "component_sensitivities.html", output_dir / "component_sensitivities.html",
           styles, plotly, "sensitivity", True, True)
    return True
