"""Validate and render EU CRM coverage from the signed SWEET-SURE scoring ledgers."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
RUN = HERE.parents[1] / "results/stem_construction_metals"
LIFECYCLE = RUN / "maintenance/lifecycle"
SCENARIOS = ("SPS1", "SPS2", "SPS3", "SPS4")
KEYS = ["scenario", "year", "phase", "material", "boundary", "series"]
KG_RU = "HydroPilot first-fill refined Ru"


def baseline_extraction(coverage):
    out = []
    for scenario in SCENARIOS:
        root = LIFECYCLE / "scores" / f"{scenario}_bas0_linear"
        for filename in ("annual_phase_totals.csv", "undated_maintenance_totals.csv"):
            raw = pd.read_csv(root / filename)
            filtered = raw.loc[raw.method_family.eq("RELICS extraction via Edges")
                               & raw.indicator.isin(coverage.material)]
            table = filtered.rename(columns={"event_year": "year", "indicator": "material", "scheduled_score_kg": "kg"})
            if filename.startswith("undated"):
                table = table.assign(year=pd.NA)
            out.append(table.assign(scenario=scenario, series=table.material, boundary="extraction")[KEYS + ["kg"]])
    return pd.concat(out, ignore_index=True).groupby(KEYS, as_index=False, dropna=False).kg.sum()


def ru_cases(stage):
    controls = pd.read_csv(stage / "ru_refinery_controls.csv")
    assert len(controls) == 40 and set(controls.location) == {"ZA", "RU"}
    assert controls.groupby(["scenario", "location"]).size().eq(5).all()
    assert controls.kg_extraction_per_kg_refined.gt(0).all()
    controls["anchor"] = controls.database.str.extract(r"-(20\d{2})-")[0].astype(int)
    loading = pd.read_csv(RUN / "hydropilot/unlinked_refined_metals.csv").query("metal == 'Ruthenium'").iloc[0]
    cohorts = pd.read_csv(RUN / "end_of_life/retirement_cohorts.csv")
    charge = cohorts.loc[cohorts.equipment.eq(loading.equipment)].groupby(
        ["scenario", "installation_year"], as_index=False).construction_bundles.sum()
    charge["kg"] = charge.construction_bundles * loading.kilogram_per_build
    charge = charge.rename(columns={"installation_year": "year"}).assign(phase="construction", material="Ruthenium")
    charge.assign(kg_per_reference_bundle=loading.kilogram_per_build,
                  supply_status="unverified mix; extraction not in base case").to_csv(
        stage / "hydropilot_first_fill.csv", index=False)
    rows = [charge.assign(boundary="contained element", series=KG_RU)]
    for (scenario, location), factors in controls.groupby(["scenario", "location"]):
        same = charge.loc[charge.scenario.eq(scenario)]
        factors = factors.sort_values("anchor")
        kg = same.kg * np.interp(same.year, factors.anchor, factors.kg_extraction_per_kg_refined)
        rows.append(same.assign(kg=kg, boundary="sensitivity",
                                series=f"HydroPilot Ru extraction · {location} refinery gate"))
    check = charge.loc[charge.year.between(2025, 2050)].groupby("scenario").kg.sum()
    reference = pd.read_csv(LIFECYCLE / "eu_crm_audit/hydropilot_ru_unscored.csv").set_index("scenario")
    np.testing.assert_allclose(check.sort_index(), reference.unscored_ru_first_fill_kg.sort_index(), rtol=1e-12)
    result = pd.concat(rows, ignore_index=True)
    result["scenario"] = result.scenario.str.removesuffix("_bas0")
    return result[KEYS + ["kg"]]


def build(stage, output):
    output.mkdir(parents=True, exist_ok=True)
    config = yaml.safe_load((HERE / "eu_crm_boundaries.yaml").read_text())
    coverage = pd.read_csv(LIFECYCLE / "eu_crm_audit/eu_crm_coverage.csv")
    assert coverage.eu_crm.nunique() == 34 and len(coverage) == 204
    extracted = baseline_extraction(coverage)
    calendar = pd.read_csv(stage / "calendar_scores.csv").rename(columns={"material_or_proxy": "series"})
    calendar.scenario = calendar.scenario.str.removesuffix("_bas0")
    assert set(calendar.scenario) == set(SCENARIOS)
    present = (pd.read_csv(stage / "product_checks.csv")
               .assign(has_route=lambda x: x.consumer_columns.add(x.ungated_product_rows).gt(0))
               .groupby("material_or_proxy").has_route.any())
    assert present.reindex(["Feldspar", "Fluorspar", "Helium purified", "Phosphate rock beneficiated",
                            "Baryte as barite product", "Hard coal entering coke production"]).all()
    definitions = {}
    additions = []
    for series, (material, boundary, note) in config["products"].items():
        supported = bool(present.get(series, False))
        definitions[series] = {"material": material, "boundary": boundary, "note": note, "supported": supported}
        if supported:
            additions.append(calendar.loc[calendar.series.eq(series) & calendar.boundary.eq("named technosphere inputs")].assign(material=material, boundary=boundary))
    for material in ("Lutetium", "Fluorspar"):
        rows = calendar.loc[calendar.series.eq(material) & calendar.boundary.eq("resource flow")]
        series = material if material == "Lutetium" else f"{material} in-ground extraction"
        additions.append(rows.assign(material=material, boundary="extraction", series=series))
        definitions[series] = {"material": material, "boundary": "extraction", "supported": True,
                                 "note": "Exact in-ground flow. Separate from compound or product mass."}
    name = "Contained CaF₂ in 97% fluorspar"
    fluorspar = calendar.loc[calendar.series.eq("Fluorspar") & calendar.boundary.eq("named technosphere inputs")]
    additions.append(fluorspar.assign(series=name, material="Fluorspar", boundary="contained compound", kg=fluorspar.kg*.97))
    definitions[name] = {"material": "Fluorspar", "boundary": "contained compound", "supported": True,
                         "note": "Nominal CaF₂ content at the declared 97% grade; not additive with fluorspar product or extraction."}
    salt = calendar.loc[calendar.series.eq("Nickel sulfate to direct cathode chains")]
    nickel_fraction = 58.6934 / (58.6934 + 32.06 + 4*15.999)
    name = "Nickel in named cathode precursor inputs"
    additions.append(salt.assign(series=name, material="Nickel", boundary="contained element", kg=salt.kg*nickel_fraction))
    definitions[name] = {"material": "Nickel", "boundary": "contained element", "supported": True,
                         "note": "Anhydrous NiSO₄ basis. Input proxy, not finished cathode content or certified battery grade."}

    magnet_total = calendar.loc[calendar.series.eq("B3 magnet")]
    # Counterfactuals are per-modelled kg of B3 input. They do not change the motor stock or LCIs.
    for element, series, share in (
        ("Holmium", "B3 magnet · modeled Ho input", .017894736842105265),
        ("Terbium", "B3 magnet · modeled Tb input", .005263157894736842),
        ("Holmium", "B3 magnet · illustrative grade without Ho", 0),
        ("Terbium", "B3 magnet · illustrative Dy-only grade (no Tb)", 0),
    ):
        additions.append(magnet_total.assign(series=series, material=element, boundary="sensitivity", kg=magnet_total.kg*share))
        definitions[series] = {"material": element, "boundary": "sensitivity", "supported": True,
                               "note": "Composition only, not extraction. Fixed B3 product mass, all modeled users. JRC discusses Dy/Tb grades, but no OEM-specific grade is inferred."}
    ru = ru_cases(stage)
    for series, data in ru.groupby("series"):
        definitions[series] = {"material": "Ruthenium", "boundary": data.boundary.iloc[0], "supported": True,
                               "note": ("First construction charge estimated from the catalyst ledger. No replacement quantity."
                                        if series == KG_RU else
                                        "Refinery gate only. No verified procurement mix or missing market freight is assumed.")}
    before = extracted.loc[extracted.year.between(2025, 2050)].groupby(
        ["scenario", "material"]).kg.sum().rename("recomputed")
    published = coverage.set_index(["scenario", "material"]).relics_2025_2050_kg.dropna()
    np.testing.assert_allclose(before.reindex(published.index), published, rtol=1e-10, atol=1e-12)
    independently_solved = calendar.loc[calendar.year.between(2025, 2050) & calendar.boundary.eq("resource flow")]
    independently_solved = independently_solved.groupby(["scenario", "series"]).kg.sum()
    comparable = independently_solved.index.intersection(published.index)
    np.testing.assert_allclose(independently_solved.reindex(comparable), published.reindex(comparable),
                               rtol=1e-10, atol=1e-12)
    annual = pd.concat([extracted, ru, *additions], ignore_index=True)[KEYS + ["kg"]]
    assert not annual.duplicated(KEYS).any() and np.isfinite(annual.kg).all()
    annual_export = annual.assign(year=annual.year.astype("Int64")).sort_values(KEYS)
    annual_export.to_csv(output / "eu_crm_annual.csv", index=False)

    daily = annual.loc[annual.year.between(2025, 2050)].groupby(
        ["scenario", "material", "boundary", "series"], as_index=False).kg.sum()
    lookup = {(r.scenario, r.material): r for r in coverage.itertuples(index=False)}
    rows = []
    for r in daily.itertuples(index=False):
        entry = lookup[r.scenario, r.material]
        default = ("exact zero" if r.kg == 0 else "background trace" if abs(r.kg) < 1 else "measured")
        status, note = config["findings"].get(r.material, [default, "Existing primary extraction score."])
        if r.series in definitions:
            definition = definitions[r.series]
            note = definition["note"]
            if r.boundary == "sensitivity":
                status = "sensitivity"
            elif r.boundary == "proxy" or r.series == "Nickel in named cathode precursor inputs":
                status = "proxy"
            elif r.series == KG_RU:
                status = "composition estimate"
            elif r.series == "Lutetium":
                status = "background trace"
            else:
                status = default
        old = entry.relics_2025_2050_kg if r.boundary == "extraction" and r.material == r.series else None
        rows.append((entry.eu_crm, r.scenario, r.material, r.boundary, r.series, status, old, r.kg, note))
    for series, d in definitions.items():
        if d["supported"]:
            continue
        for scenario in SCENARIOS:
            entry = lookup[scenario, d["material"]]
            rows.append((entry.eu_crm, scenario, d["material"], d["boundary"], series, "unreported data", None, None,
                         d["note"] + " No exact supplier boundary in these editions."))
    for (scenario, material), entry in lookup.items():
        if material in set(daily.material):
            continue
        status, note = config["findings"].get(material, ["unreported data", "No verified measure."])
        rows.append((entry.eu_crm, scenario, material, "unavailable", material, status, None, None, note))
    report = pd.DataFrame(rows, columns=["eu_crm", "scenario", "material", "boundary", "series",
                                       "status", "before_kg", "after_kg", "note"])
    assert report.groupby("scenario").material.nunique().eq(51).all()
    report = report.sort_values(["eu_crm", "material", "scenario", "boundary", "series"])
    report.to_csv(output / "eu_crm_before_after.csv", index=False)
    expanded = coverage.merge(report, on=["eu_crm", "scenario", "material"], validate="one_to_many")
    expanded.to_csv(output / "eu_crm_coverage.csv", index=False)

    # Keep the full phase export and compact the embedded time series over phases for browsing.
    chart = annual.groupby(["scenario", "year", "material", "boundary", "series"],
                           as_index=False, dropna=False).kg.sum()
    as_records = lambda frame: json.loads(frame.to_json(orient="records", double_precision=15))
    data = {"rows": as_records(report), "chart": as_records(chart)}
    page = (HERE / "eu_crm_dashboard.html").read_text()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    (output / "eu_crms.html").write_text(page.replace("__CRM_DATA__", payload))
    details = {"annex_entries": 34, "materials_per_scenario": 51, "scenarios": list(SCENARIOS),
               "database_editions": int(len(pd.read_csv(stage / "commodity_solve_checks.csv"))),
               "independently_reconciled_extraction_totals": len(comparable),
               "published_extraction_totals_unchanged": int(len(published)),
               "annual_rows": len(annual), "refinery_controls": 40,
               "input_hashes": {}}
    assert details["database_editions"] == 20
    for name in ("calendar_scores.csv", "ru_refinery_controls.csv", "product_checks.csv"):
        with (stage/name).open("rb") as f:
            details["input_hashes"][name] = file_digest(f, "sha256").hexdigest()
    (stage / "dashboard_validation.json").write_text(json.dumps(details, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.stage, args.output)
