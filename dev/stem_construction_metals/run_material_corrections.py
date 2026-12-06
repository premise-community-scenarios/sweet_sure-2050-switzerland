"""Build and score the separate SWEET-SURE material correction pilot."""

import argparse
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import bw2data as bd
from bw2io import ExcelImporter
from openpyxl import Workbook
import numpy as np
import pandas as pd

from .lifecycle_score_interpolation import interpolate_demands
from .material_intensity_audit import COHORT, OUTPUT as AUDIT, REGISTRY, unit_scores
from .material_correction_inventory import CONFIG, GLIDERS, OUTPUT, Corrections
from .score_lifecycle import EVENT, INVENTORY, MAPPING, RUN, edition_scores, load_demands, methods, sha256


def deliver_workbook(delta, scenario, sources):
    book = Workbook()
    sheet = book.active
    sheet.title = "Inventory"
    database = f"sweet-sure-material-corrections-{scenario}"
    sheet.append(("Database", database))
    grouping = ["design_database", "equipment", "module", "phase"]
    signatures = [*INVENTORY, "name", "product", "location", "unit"]
    for (edition, asset, module, phase), rows in delta.groupby(grouping):
        # One reference recipe for each distinct amount vector in this edition.
        vectors = rows.groupby([*EVENT, *signatures], dropna=False).amount_per_bundle.sum().reset_index()
        seen = set()
        for _, event in vectors.groupby(EVENT, sort=False, dropna=False):
            data = tuple(sorted(zip(event.name, event["product"], event.location, event.unit, event.amount_per_bundle)))
            if data in seen:
                continue
            seen.add(data)
            label = f"sweet-sure {module} correction, {asset}, {phase}, {edition}, recipe {len(seen)}"
            sheet.append(())
            for key, value in (
                ("Activity", label), ("reference product", label), ("location", "CH"), ("unit", "unit"),
                ("production amount", 1), ("type", "processwithreferenceproduct"),
                ("code", uuid5(NAMESPACE_URL, f"{database}/{label}").hex),
                ("comment", "Signed change per original STEM construction bundle. Add to the corresponding baseline event once."),
                ("source", sources[module]),
            ):
                sheet.append((key, value))
            sheet.append(("Exchanges",))
            sheet.append(("name", "reference product", "location", "unit", "amount", "type"))
            sheet.append((label, label, "CH", "unit", 1.0, "production"))
            for name, product, location, unit, amount in data:
                if amount:
                    sheet.append((name, product, location, unit, amount, "technosphere"))
    info = book.create_sheet("README")
    info.append(("skip",))
    info.append(("Signed corrections relative to the original SPS installation, maintenance and retirement recipes.",))
    info.append(("Relink against the named ecoinvent 3.12 cutoff STEM edition. Local pilot and score-comparison artifact.",))
    path = OUTPUT / f"{scenario}_inventory_corrections.xlsx"
    book.save(path)
    importer = ExcelImporter(path)
    importer.apply_strategies()
    if not importer.data or any(sum(exc["type"] == "production" for exc in activity["exchanges"]) != 1
                               for activity in importer.data):
        raise ValueError("Correction workbook did not round-trip through bw2io")
    return len(importer.data)


def summarize(delta, control_deltas, scenario):
    base = pd.read_parquet(AUDIT / f"{scenario}.parquet")
    construction = delta.loc[delta.phase.eq("construction")].groupby(
        [*COHORT, "method_family", "indicator"], as_index=False
    ).delta_per_bundle_kg.sum()
    first = base.merge(construction, on=[*COHORT, "method_family", "indicator"], how="inner", validate="one_to_one")
    first["before_kg_per_unit"] = first.kg_per_unit
    first["after_kg_per_unit"] = (first.kg_per_bundle + first.delta_per_bundle_kg) / first.basis_per_bundle
    first["after_scheduled_kg"] = first.scheduled_kg + first.delta_per_bundle_kg * first.construction_bundles
    first.to_parquet(OUTPUT / f"{scenario}_before_after_cohorts.parquet", index=False)
    by = first.groupby(["equipment", "unit_basis", "method_family", "indicator"], as_index=False).agg(
        before_median_kg_per_unit=("before_kg_per_unit", "median"),
        after_median_kg_per_unit=("after_kg_per_unit", "median"),
        before_scheduled_kg=("scheduled_kg", "sum"), after_scheduled_kg=("after_scheduled_kg", "sum"),
        cohorts=("installation_year", "size"),
    )
    by.to_csv(OUTPUT / f"{scenario}_before_after.csv", index=False)
    stationary = first.loc[first.equipment.str.fullmatch(r"battery_.*_lfp") & first.indicator.eq("Tantalum")]
    stationary = stationary.merge(control_deltas, on=[*COHORT, "method_family"], validate="one_to_one")
    stationary["half_control_input_kg_per_kWh"] = stationary.after_kg_per_unit - .5 * stationary.control_score / stationary.basis_per_bundle
    stationary["double_control_input_kg_per_kWh"] = stationary.after_kg_per_unit + stationary.control_score / stationary.basis_per_bundle
    stationary.groupby(["equipment", "method_family"])[[
        "before_kg_per_unit", "after_kg_per_unit", "half_control_input_kg_per_kWh", "double_control_input_kg_per_kWh"
    ]].median().to_csv(OUTPUT / f"{scenario}_stationary_tantalum_sensitivity.csv")
    by_annual = delta.groupby(["phase", "event_year", "module", "method_family", "indicator"], as_index=False,
                              dropna=False).delta_scheduled_kg.sum()
    by_annual.to_csv(OUTPUT / f"{scenario}_annual_deltas.csv", index=False)


def calculate(delta, catalogue, scenario, solver):
    editions = {row["year"]: row["database"] for row in catalogue["databases"] if row["scenario"] == scenario}
    schedule, plan, interpolation = interpolate_demands(delta, editions)
    registry = json.loads(REGISTRY.read_text())
    metals = [item for item in registry["methods"] if item["family"] in {"Refined-metal inputs", "Alloy inputs"}]
    bio_names = {db for row in catalogue["databases"] if row["scenario"] == scenario for db in row["dependencies"]}
    biosphere = {(flow.key[0], flow.key[1]): {"name": flow["name"], "categories": tuple(flow["categories"]), "unit": flow["unit"]}
                 for database in sorted(bio_names) for flow in bd.Database(database)}
    relics = [method for method in methods(MAPPING, biosphere) if method["method_family"] == "RELICS extraction via Edges"]
    tables, checks, control_scores = [], [], []
    with (OUTPUT / f"{scenario}_edges.log").open("w") as log:
        for database, rows in schedule.groupby("inventory_database"):
            print(f"Scoring {database}, {len(rows)} correction exchanges", flush=True)
            refined, refined_audit = unit_scores(database, rows, metals, scenario, solver)
            # RELICS edition scores return absolute-reference-unit scores, while
            # the ledger carries signed quantities and raw matrix demands.
            relic, relic_audit = edition_scores(database, rows, relics, solver, log)
            for scores, families, factor in (
                (refined, {m["label"]: m["family"] for m in metals}, 1),
                (relic, {m["indicator"]: "RELICS extraction" for m in relics}, relic.reference_direction),
            ):
                labels = list(families)
                scores[labels] = scores[labels].mul(factor, axis=0)
                linked = rows.merge(scores[[*INVENTORY, *labels]], on=INVENTORY, validate="many_to_one")
                if len(linked) != len(rows):
                    raise ValueError(f"Missing correction scores for {database}")
                if "Tantalum" in labels:
                    source = linked.loc[linked.reason.eq("install separated CLIC battery controls")].copy()
                    source["control_score"] = source["Tantalum"] * source.amount_per_bundle
                    source["method_family"] = families["Tantalum"]
                    control_scores.append(source[[*COHORT, "method_family", "control_score"]])
                context = [*EVENT, "module", "construction_bundles"]
                table = linked[context].join(linked[labels].mul(linked.amount_per_bundle, axis=0))
                table = table.groupby(context, dropna=False, as_index=False)[labels].sum()
                long = table.melt(id_vars=context, var_name="indicator", value_name="delta_per_bundle_kg")
                long["method_family"] = long.indicator.map(families)
                tables.append(long)
            checks.append({"database": database, "refined": refined_audit, "relics": relic_audit})
    combined = pd.concat(tables).groupby(
        [*EVENT, "module", "construction_bundles", "method_family", "indicator"], as_index=False, dropna=False
    ).delta_per_bundle_kg.sum()
    combined["delta_scheduled_kg"] = combined.delta_per_bundle_kg * combined.construction_bundles
    if not np.isfinite(combined.delta_scheduled_kg.to_numpy()).all():
        raise ValueError("Non-finite correction scores")
    controls = pd.concat(control_scores).groupby([*COHORT, "method_family"], as_index=False).control_score.sum()
    return combined, controls, checks, interpolation


def run(scenario, solver, raw_glider, case, reuse_ledger):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    ledger_path = OUTPUT / f"{scenario}_corrections.parquet"
    if reuse_ledger:
        delta = pd.read_parquet(ledger_path)
    else:
        recipes = Corrections(raw_glider, case)
        delta = recipes.build(load_demands(scenario))
        delta.to_parquet(ledger_path, index=False)
        pd.DataFrame(recipes.controls, columns=["equipment", "database", "check", "amount"]).drop_duplicates().to_csv(
            OUTPUT / f"{scenario}_physical_checks.csv", index=False)
        source = recipes.config["sources"]
        print(f"{len(delta):,} correction rows linked", flush=True)
        deliver_workbook(delta, scenario, {"glider": source["glider"], "hydro windings": source["hydro"],
                                          "stationary controls": source["battery_controls"],
                                          "condensing boiler": source["boiler_composition"]})
    results, controls, checks, interpolation = calculate(delta, catalogue, scenario, solver)
    results.to_parquet(OUTPUT / f"{scenario}_score_deltas.parquet", index=False)
    summarize(results, controls, scenario)
    provenance = {"scenario": scenario, "glider_electronics_case": case, "background_project": catalogue["project"],
                  "premise_revision": catalogue["premise_revision"], "checks": checks,
                  "cohorts": len(delta[COHORT].drop_duplicates()), "corrected_designs": int(delta.equipment.nunique()),
                  "interpolation": interpolation.to_dict("records"),
                  "source_SHA256": {p.name: sha256(p) for p in (CONFIG, raw_glider, GLIDERS / f"gliders_{case}.xlsx", ledger_path)}}
    (OUTPUT / f"{scenario}_validation.json").write_text(json.dumps(provenance, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="SPS1_bas0")
    parser.add_argument("--solver-python", type=Path, required=True)
    parser.add_argument("--futuram", type=Path, required=True)
    parser.add_argument("--case", default="central", choices=["lower", "central", "higher"])
    parser.add_argument("--reuse-ledger", action="store_true")
    args = parser.parse_args()
    run(args.scenario, args.solver_python, args.futuram, args.case, args.reuse_ledger)
