"""Summarize normalized intensities and attach documented engineering benchmarks."""

from pathlib import Path
import json
import re

import numpy as np
import pandas as pd
from openpyxl.utils import get_column_letter
import yaml

from .material_intensity_audit import OUTPUT, ratings


BENCHMARKS = Path(__file__).with_name("material_benchmarks.yaml")
TRANSPORT_SOURCE = "https://pmc.ncbi.nlm.nih.gov/articles/PMC7391239/#tbl0004"
EMPD_SOURCE = "https://apps.openei.org/EMPD/public/csv/current_material_quantity_per_plant.csv"
# Seck et al. Table 4. Order: ICE, HEV, PHEV, BEV, FCEV.
ROAD_COPPER = {
    "small passenger car": (25.9, 46.2, 52.8, 84.9, 52.8),
    "medium passenger car": (26.4, 60.6, 71.3, 121.3, 67.6),
    "large passenger car": (33.5, 83, 98.5, 172, 97.9),
    "bus": (90.5, 224, 265.8, 369, 210.1),
    "minibus": (54.9, 136, 161.4, 224, 127.5),
    "light commercial vehicle": (39.1, 96.8, 114.9, 200.6, 114.2),
    "heavy commercial vehicle": (190.5, 471.6, 559.7, 776.8, 442.2),
}
PV_FACILITIES = {
    "pv_domestic": "Solar PV - Residential Rooftop",
    "pv_commercial": "Solar PV - Commercial Rooftop",
    "pv_utility": "Solar PV - c-Si UPV",
    "wind": "land-based wind",
}
METHOD_FAMILY = {"Iron and steel alloys": "Alloy inputs", "Aluminium alloys": "Alloy inputs"}


def record(asset, material, bounds, source, reference, comparability):
    return {"equipment": asset.equipment, "unit_basis": asset.unit_basis, "indicator": material,
            "method_family": METHOD_FAMILY.get(material, "Refined-metal inputs"), "benchmark_low": bounds[0],
            "benchmark_high": bounds[1], "benchmark_source": source, "benchmark_reference": reference,
            "comparability": comparability}


def benchmark_rows(assets):
    definitions = yaml.safe_load(BENCHMARKS.read_text())
    for definition in definitions.values():
        matched = assets[assets.equipment.str.fullmatch(definition["equipment"])]
        if matched.empty or not matched.unit_basis.eq(definition["basis"]).all():
            raise ValueError(f"Benchmark does not match the declared normalization: {definition['equipment']}")
        for asset in matched.itertuples(index=False):
            for metal, values in definition["metals"].items():
                bounds = [value / definition.get("divide_by", 1) for value in values]
                source = definition.get("metal_references", {}).get(metal, definition["source"])
                yield record(asset, metal, bounds, source, definition["reference"], definition["comparability"])
    empd = pd.read_csv(OUTPUT / "sources/empd_plant.csv")
    empd["kg_per_kW"] = empd.kg_per_plant / empd.assumed_plant_size_mw / 1000
    for asset in assets.loc[assets.equipment.isin(PV_FACILITIES)].itertuples(index=False):
        group = empd[empd.facility_id.eq(PV_FACILITIES[asset.equipment])]
        groups = {
            "Iron and steel alloys": group.level_1_analysis_group.isin(["steel", "cast iron"]),
            "Aluminium alloys": group.material_type_id.eq("aluminum"),
            "Copper": group.material_type_id.eq("copper"),
        }
        if asset.unit_basis == "kWp":
            groups["Silicon"] = group.material_type_id.eq("silicon")
        for metal, mask in groups.items():
            value = group.loc[mask, "kg_per_kW"].sum()
            yield record(asset, metal, [value, value], EMPD_SOURCE, f"EMPD current plant: {PV_FACILITIES[asset.equipment]}",
                         "Plant design estimate; separate fitted metals from upstream purchases and check grid-connection scope.")
    for asset in assets.loc[assets.unit_basis.eq("vehicle")].itertuples(index=False):
        name = asset.equipment
        if asset.group == "cars":
            size = "large" if "large" in name else "medium" if "medium" in name else "small"
            vehicle = f"{size} passenger car"
        elif "urban buses" in asset.group or "coaches" in asset.group:
            vehicle = "minibus" if re.search(r"mini|midi", name) else "bus"
        elif asset.group == "light duty vehicles":
            vehicle = "light commercial vehicle"
        elif asset.group == "heavy duty vehicles":
            vehicle = "heavy commercial vehicle"
        else:
            raise ValueError(f"Unclassified transport asset {name}")
        powertrain = next((index for token, index in (
            ("fuel cell", 4), ("battery electric", 3), ("plugin", 2), ("mild_hybrid", 0), ("hybrid", 1)
        ) if token in name), 0)
        value = ROAD_COPPER[vehicle][powertrain]
        yield record(asset, "Copper", [value, value], TRANSPORT_SOURCE,
                     f"Seck et al. Table 4, {vehicle}, {('ICE', 'HEV', 'PHEV', 'BEV', 'FCEV')[powertrain]}",
                     "Technology-class engineering analogue. Copper scales with size, battery and auxiliary scope.")


def main():
    phases = pd.concat([pd.read_parquet(path) for path in sorted(OUTPUT.glob("SPS*_bas0.parquet"))], ignore_index=True)
    assets = phases.groupby(["equipment", "unit_basis"], sort=False).group.agg(
        lambda groups: " / ".join(sorted(set(groups)))
    ).reset_index()
    # Retain the specified nuclear reference even though it has opening stock only.
    nuclear = ratings().loc[lambda d: d.equipment.eq("nuclear"), assets.columns].drop_duplicates()
    assets = pd.concat([assets, nuclear], ignore_index=True)
    if assets.equipment.duplicated().any():
        raise ValueError("Conflicting unit or group for an asset.")
    cohorts = phases[["scenario", "stem_variable", "equipment", "installation_year", "construction_bundles", "basis_per_bundle"]].drop_duplicates()
    if len(cohorts) != len(pd.read_csv(OUTPUT.parent / "end_of_life/retirement_cohorts.csv")):
        raise ValueError("Construction-cohort scope differs from the delivered retirement ledger.")
    cohort_key = ["scenario", "stem_variable", "installation_year"]
    if cohorts.duplicated(cohort_key).any():
        raise ValueError("Duplicate construction cohorts.")
    phases["deployed_units"] = phases.basis_per_bundle * phases.construction_bundles
    by_design = ["equipment", "unit_basis", "method_family", "indicator"]
    summary = phases.groupby(by_design, sort=True).agg(
        cohort_count=("kg_per_unit", "size"), first_year=("installation_year", "min"), last_year=("installation_year", "max"),
        min_kg_per_unit=("kg_per_unit", "min"), median_kg_per_unit=("kg_per_unit", "median"),
        max_kg_per_unit=("kg_per_unit", "max"), scheduled_kg=("scheduled_kg", "sum"),
        deployed_units=("deployed_units", "sum"),
    ).reset_index()
    summary["deployment_weighted_kg_per_unit"] = summary.scheduled_kg / summary.deployed_units
    summary = summary.merge(assets, on=["equipment", "unit_basis"], validate="many_to_one")
    bench = pd.DataFrame(benchmark_rows(assets))
    fore = pd.read_csv(OUTPUT / "foreground_metal_subtotals.csv").rename(columns={"kg_per_unit": "foreground_feed_kg_per_unit"})
    fore = fore[["equipment", "unit_basis", "indicator", "design_database", "foreground_feed_kg_per_unit"]]
    comparison = bench.merge(summary, on=by_design, how="left", validate="many_to_one").merge(
        fore, on=["equipment", "unit_basis", "indicator"], how="left", validate="many_to_one")
    ratio_labels = ["below half the benchmark low", "above twice the benchmark high"]
    comparison["screening_status"] = np.select(
        [comparison.equipment.eq("nuclear"), comparison.median_kg_per_unit.isna(),
         comparison.median_kg_per_unit < 0.5 * comparison.benchmark_low,
         comparison.median_kg_per_unit > 2 * comparison.benchmark_high],
        ["reference only, opening stock", "no equivalent refined indicator", *ratio_labels],
        default="within the screening window")
    comparison["model_to_benchmark_midpoint"] = (
        comparison.median_kg_per_unit / comparison[["benchmark_low", "benchmark_high"]].mean(axis=1))
    comparison["foreground_to_benchmark_midpoint"] = (
        comparison.foreground_feed_kg_per_unit / comparison[["benchmark_low", "benchmark_high"]].mean(axis=1))
    scenario_summary = phases.groupby(["scenario", *by_design], sort=True).agg(
        scheduled_kg=("scheduled_kg", "sum"), deployed_units=("deployed_units", "sum")
    ).reset_index()
    scenario_summary["deployment_weighted_kg_per_unit"] = scenario_summary.scheduled_kg / scenario_summary.deployed_units
    coverage = assets.merge(cohorts.groupby("equipment").size().rename("cohorts"), on="equipment", how="left")
    coverage = coverage.merge(comparison.groupby("equipment").size().rename("numerical_benchmarks"),
                              on="equipment", how="left")
    coverage = coverage.merge(fore.groupby("equipment").indicator.nunique().rename("explicit_feed_indicators"),
                              on="equipment", how="left")
    for col in ["cohorts", "numerical_benchmarks", "explicit_feed_indicators"]:
        coverage[col] = coverage[col].fillna(0).astype(int)
    coverage["coverage_note"] = np.select(
        [coverage.equipment.eq("nuclear"), coverage.numerical_benchmarks.gt(0)],
        ["Opening stock; construction reference included in the foreground trace.",
         "Numerical source available; see comparison boundary and match notes."],
        default="Normalized and traced where possible; no quantitative comparator with a credible matching scope.")
    coverage.to_csv(OUTPUT / "asset_coverage.csv", index=False)
    summary.to_csv(OUTPUT / "asset_intensities.csv.gz", compression="gzip", index=False)
    comparison.to_csv(OUTPUT / "benchmark_comparison.csv", index=False)
    contents = {
        "Read me": pd.DataFrame({"definition": [
            "New construction only. Upstream refined inputs, alloy flows, mine extraction and explicit foreground subtotals have different boundaries.",
            "The numerical comparison is a plausibility screen. Source matches and units are shown on each benchmark row.",
            "The foreground subtotal stops at named equipment boundaries and gives a partial inventory. Null indicates no explicit path captured.",
            "The ratio divides the unweighted model median for all scored cohorts by the midpoint of the benchmark band.",
            "Cross-scenario scheduled kg and deployed-unit sums are descriptive audit weights. The four scenarios are alternatives. Use Scenario intensities for individual totals.",
            "kg/kW values use the documented electrical, thermal, peak PV, fuel output or hydrogen LHV capacity as labelled. Battery storage is kg/kWh.",
            "Cohort-level results and scripts accompany this workbook. Nuclear is opening stock and appears with a separate reference construction subtotal.",
        ]}),
        "Asset coverage": coverage,
        "Benchmark comparison": comparison,
        "Normalized intensities": summary,
        "Explicit foreground feeds": fore,
        "Scenario intensities": scenario_summary,
    }
    with pd.ExcelWriter(OUTPUT / "asset_material_intensity_audit.xlsx", engine="openpyxl") as writer:
        for name, frame in contents.items():
            frame.to_excel(writer, sheet_name=name, index=False)
            sheet = writer.sheets[name]
            sheet.freeze_panes = "B2"
            sheet.auto_filter.ref = sheet.dimensions
            for index, col in enumerate(frame, start=1):
                content = frame[col].dropna().astype(str).head(20)
                size = max([len(str(col)), *content.str.len()])
                sheet.column_dimensions[get_column_letter(index)].width = min(65, max(14, size + 2))
    print(json.dumps({"cohorts": len(cohorts), "scored_assets": int(assets.equipment.nunique()) - 1,
                      "benchmarked_scored_assets": int(coverage.numerical_benchmarks.gt(0).sum()) - 1,
                      "numerical_benchmark_rows": len(comparison),
                      "statuses": comparison.screening_status.value_counts().to_dict()}, indent=2))


if __name__ == "__main__":
    main()
