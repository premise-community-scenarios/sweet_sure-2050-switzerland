"""Score component substitutions on the frozen SPS cohort schedule."""

import argparse
from contextlib import redirect_stdout
from pathlib import Path
import json

import bw2data as bd
from bw2calc import LCA
from edges.matrix_builders import build_technosphere_edges_matrix
from edges.utils import get_flow_matrix_positions
import numpy as np
import pandas as pd

from dev.refined_metal_edges import characterize

from .component_sensitivity_inventory import BUILD, CONFIG, CONSTRUCTION, RETIREMENT, Substitutions
from .component_sensitivity_solver import forward_scores
from .lifecycle_edges_methods import calculate_kernels, methods
from .lifecycle_score_interpolation import interpolate_demands, verify_reference_directions
from .score_lifecycle import COHORT, COHORTS, EVENT, INVENTORY, LEDGER, MAPPING, REPO, RUN, load_demands, sha256
from .vehicle_pack_hardware import ARCHIVE_MANIFEST, CONFIG as PACK_HARDWARE


OUTPUT = RUN / "maintenance/lifecycle/component_sensitivities"
REFINED = REPO / "results/stem_2026_11_24/refined_metals/method_registry.json"
CATALOGUE = RUN / "brightway/databases.json"
GROUP = ["case", "event_year"]


def inventory_for_cases(rows, substitutions):
    scored = rows.loc[rows.included & rows.is_linked & rows.phase.eq("construction")]
    cases, audit = [], []
    for case in substitutions.cases:
        affected = scored.loc[scored.equipment.str.fullmatch(case["equipment"])].copy()
        if affected.empty:
            raise ValueError(f"No cohorts for {case['id']}")
        affected["case"] = case["id"]
        affected["alternative"] = False
        cases.append(affected)
        cohort_fields = [*COHORT, "equipment", "event_year", "construction_bundles"]
        for (database, equipment), group in affected.groupby(["inventory_database", "equipment"]):
            cohorts = group[cohort_fields].drop_duplicates()
            if cohorts.duplicated(COHORT).any():
                raise ValueError(f"Conflicting build cohorts for {case['id']}/{database}/{equipment}")
            first = group.loc[group.installation_year.eq(cohorts.installation_year.iloc[0])
                              & group.stem_variable.eq(cohorts.stem_variable.iloc[0])]
            keys = ["code", "inventory_role", "amount_per_bundle"]
            recipes = group.groupby(COHORT)[keys].agg(tuple)
            recipe = sorted(first[keys].itertuples(index=False, name=None))
            if not all(sorted(zip(*record, strict=True)) == recipe
                       for record in recipes.itertuples(index=False, name=None)):
                raise ValueError(f"Construction recipe changes within {database}/{equipment}")
            if first.is_biosphere.any():
                raise ValueError(f"Expected technosphere build recipe in {database}/{equipment}")
            entries = []
            for node, amount in substitutions.changes(case, first):
                entries.append({"case": case["id"], "inventory_database": database, "code": node["code"],
                                "name": node["name"], "product": node["reference product"],
                                "location": node["location"], "unit": node["unit"], "amount_per_bundle": amount})
            if entries:
                change = cohorts.merge(pd.DataFrame(entries), how="cross").assign(
                    included=True, is_linked=True, is_biosphere=False, phase="construction", alternative=True)
                change["scheduled_amount"] = change.construction_bundles * change.amount_per_bundle
                audit.extend({**entry, "equipment": equipment, "cohorts": len(cohorts)} for entry in entries)
                cases.append(change)
    return pd.concat(cases, ignore_index=True), pd.DataFrame(audit)


def inventory_for_pv_treatment(rows, substitutions, cases):
    scored = rows.loc[rows.included & rows.is_linked]
    construction = scored.loc[scored.phase.eq("construction")]
    retirement = scored.loc[scored.phase.eq("end_of_life")
                            & scored["product"].eq("used crystalline silicon photovoltaic module")]
    portfolios, audit = [], []
    for case in cases:
        affected = retirement.loc[retirement.equipment.str.fullmatch(case["equipment"])].copy()
        affected["case"] = case["id"]
        affected["alternative"] = False
        portfolios.append(affected)
        build = construction.loc[construction.equipment.str.fullmatch(case["equipment"])]
        cohorts = build[[*COHORT, "inventory_database"]].drop_duplicates().rename(
            columns={"inventory_database": "build_database"})
        affected = affected.merge(cohorts, on=COHORT, how="left", validate="many_to_one")
        if affected.empty or affected.build_database.isna().any():
            raise ValueError(f"Missing cohort or treatment for {case['id']}")
        for (build_db, event_db), events in affected.groupby(["build_database", "inventory_database"]):
            recipe = build.loc[build.inventory_database.eq(build_db)]
            first = recipe.iloc[0]
            first_recipe = recipe.loc[recipe.stem_variable.eq(first.stem_variable)
                                      & recipe.installation_year.eq(first.installation_year)]
            selector, ratio = substitutions.module_treatment(case, first_recipe)
            target = substitutions.alternative(event_db, selector, "kilogram")
            production, = target.production()
            if production["amount"] != 1 or events.amount_per_bundle.le(0).any():
                raise ValueError(f"Unexpected waste treatment sign for {case['id']}")
            portfolios.append(events.assign(
                alternative=True, scheduled_amount=-events.scheduled_amount, amount_per_bundle=-events.amount_per_bundle))
            portfolios.append(events.assign(
                alternative=True, code=target["code"], name=target["name"], product=target["reference product"],
                location=target["location"], unit=target["unit"],
                scheduled_amount=events.scheduled_amount * ratio, amount_per_bundle=events.amount_per_bundle * ratio))
            audit.append({"case": case["id"], "build_database": build_db, "inventory_database": event_db,
                          "name": target["name"], "product": target["reference product"], "code": target["code"],
                          "module_mass_ratio": ratio, "scheduled_rows": len(events)})
    return pd.concat(portfolios, ignore_index=True), pd.DataFrame(audit)


def score_edition(database, rows, extraction, refined, solver_python, log):
    ids = {code: bd.get_node(database=database, code=code).id for code in rows.code.unique()}
    lca = LCA({next(iter(ids.values())): 1})
    lca.load_lci_data()
    if lca.dicts.activity != lca.dicts.product:
        raise ValueError(f"Unaligned matrix in {database}")
    matrix = lca.technosphere_matrix.tocsc().astype(float)
    nodes = {node["position"]: node for node in get_flow_matrix_positions(lca.dicts.activity)}
    biosphere = {node["position"]: {**node, "categories": tuple(node["categories"])}
                 for node in get_flow_matrix_positions(lca.dicts.biosphere)}
    selected = np.array([lca.dicts.product[node] for node in ids.values()])
    signs = np.sign(matrix.diagonal()[selected])
    if not np.isin(signs, [-1, 1]).all():
        raise ValueError(f"Invalid reference directions in {database}")
    unit_edges = build_technosphere_edges_matrix(matrix, np.ones(matrix.shape[1])).tocsr()
    tech = matrix.tocsr()
    kernels, direct, coverage = [], [], []
    with redirect_stdout(log):
        extract_kernel, counts = calculate_kernels(lca, nodes, biosphere, extraction)
        for entry in refined:
            definition = entry["definition"]
            factors = {p["product"]: p["factor"] for p in definition["products"]}
            coefficients, _, audit = characterize(tech, nodes, np.ones(matrix.shape[1]), definition,
                                                    inventory=unit_edges)
            kernels.append(np.asarray(coefficients.multiply(unit_edges).sum(axis=0)).ravel())
            # A foreground demand for a refined product crosses the same boundary
            # as a purchase by a consumer outside that product chain.
            direct.append([factors.get(nodes[i]["reference product"], 0.) for i in selected])
            coverage.append({"indicator": entry["label"], "supplier_activities": audit["supplier_activities"],
                             "counted_edges": audit["counted_edges"]})
    kernel = np.column_stack([extract_kernel, *kernels])
    data, test = forward_scores(matrix, kernel, selected, solver_python)
    data[:, len(extraction):] += np.array(direct).T
    columns = [row["indicator"] for row in extraction] + [row["indicator"] for row in refined]
    for code, node in ids.items():
        row = nodes[lca.dicts.product[node]]
        claimed = rows.loc[rows.code.eq(code), ["name", "product", "location", "unit"]].drop_duplicates()
        actual = tuple((row.get(field) or "") for field in ("name", "reference product", "location", "unit"))
        if list(claimed.itertuples(index=False, name=None)) != [actual]:
            raise ValueError(f"Inventory identity mismatch in {database}/{code}")
    result = pd.DataFrame(data, columns=columns).assign(inventory_database=database, code=list(ids),
                                                       reference_direction=signs)
    return result, {**test, "database": database, "unit_scores": len(result),
                    "refined_coverage": coverage, "extraction_coverage": counts}


def score_scenario(scenario, solver_python, output, pv_treatment, source=None):
    catalogue = json.loads(CATALOGUE.read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    editions = {row["year"]: row["database"] for row in catalogue["databases"]
                if row["scenario"] == scenario and row["year"] in (2025, 2030, 2035, 2040, 2050)}
    biosphere = {node.key: {"name": node["name"], "categories": tuple(node["categories"]), "unit": node["unit"]}
                 for node in bd.Database("ecoinvent-3.12-biosphere")}
    extraction = [entry for entry in methods(MAPPING, biosphere)
                  if entry["method_family"] == "RELICS extraction via Edges"]
    substitutions = Substitutions(pd.read_csv(BUILD))
    cases = [case for case in substitutions.cases if not pv_treatment or "module_waste" in case]
    focus = {metal for case in cases for metal in case["focus"]}
    refined = [entry for entry in json.loads(REFINED.read_text())["methods"]
               if entry["family"] == "Refined-metal inputs" and entry["label"] in focus]
    rows = load_demands(scenario)
    if pv_treatment:
        extraction = [entry for entry in extraction if entry["indicator"] in focus]
        inventory, edits = inventory_for_pv_treatment(rows, substitutions, cases)
    else:
        rows, _, _ = substitutions.pack_hardware.apply(rows, EVENT)
        inventory, edits = inventory_for_cases(rows, substitutions)
    if inventory.is_biosphere.any():
        raise ValueError("Sensitivity scoring requires technosphere demands")
    weighted, plan, _ = interpolate_demands(inventory, editions)
    used = set(weighted[INVENTORY].itertuples(index=False, name=None))
    # Include any source whose demand was redistributed so its sign can be checked.
    original = inventory.loc[[key not in used for key in inventory[INVENTORY].itertuples(index=False, name=None)]]
    supplemental = original.drop_duplicates(INVENTORY).assign(scheduled_amount=0.0)
    scores, validation = [], []
    print(f"{scenario}: compiled {len(edits):,} signed substitutions", flush=True)
    with (output / "edges.log").open("w") as log:
        for database, rows in pd.concat([weighted, supplemental]).groupby("inventory_database"):
            score, audit = score_edition(database, rows, extraction, refined, solver_python, log)
            scores.append(score)
            validation.append(audit)
            print(f"{database}: checked {len(score):,} supplier scores", flush=True)
    units = pd.concat(scores, ignore_index=True)
    verify_reference_directions(plan, units)
    indicators = [entry["indicator"] for entry in [*extraction, *refined]]
    scored = weighted.merge(units, on=INVENTORY, validate="many_to_one")
    if len(scored) != len(weighted):
        raise ValueError("Missing weighted sensitivity scores")
    values = scored[indicators].mul(scored.scheduled_amount, axis=0)
    amounts = scored[GROUP + ["alternative"]].join(values).groupby(GROUP + ["alternative"])[indicators].sum()
    baseline = amounts.xs(False, level="alternative")
    delta = amounts.xs(True, level="alternative").reindex(baseline.index, fill_value=0)
    source = source or RUN / "maintenance/lifecycle/scores" / f"{scenario}_linear"
    names = [entry["indicator"] for entry in extraction]
    if pv_treatment:
        saved = pd.read_csv(source / "inventory_unit_scores.csv.gz")
        saved = saved.loc[saved.indicator.isin(names)]
        original = weighted.loc[~weighted.alternative, GROUP + INVENTORY + ["scheduled_amount"]]
        joined = original.merge(saved, on=INVENTORY, how="left", validate="many_to_many")
        if joined.score_per_reference_unit_kg.isna().any() or len(joined) != len(original) * len(names):
            raise ValueError("Cannot reconcile the original PV treatment to published unit scores")
        joined["kg"] = joined.scheduled_amount * joined.score_per_reference_unit_kg * joined.reference_direction
        expected = joined.groupby(GROUP + ["indicator"]).kg.sum().unstack().reindex(columns=names)
        np.testing.assert_allclose(baseline[names].loc[expected.index], expected.to_numpy(), rtol=1e-10, atol=1e-11)
    else:
        saved = pd.read_csv(source / "event_scheduled_scores_wide.csv.gz")
        fields = [f"scheduled_kg | {name}" for name in names]
        saved = saved.loc[saved.phase.eq("construction")].rename(columns=dict(zip(fields, names, strict=True)))
        for case in cases:
            expected = saved.loc[saved.equipment.str.fullmatch(case["equipment"])].groupby("event_year")[names].sum()
            actual = baseline.loc[case["id"], names]
            if list(actual.index) != list(expected.index):
                raise ValueError(f"Calendar coverage differs from published baseline for {case['id']}")
            np.testing.assert_allclose(actual.to_numpy(), expected.to_numpy(), rtol=1e-10, atol=1e-11)
    method_rows = [{"indicator_key": entry["indicator"], "indicator": entry["indicator"], "family": "RELICS extraction"}
                   for entry in extraction] + [
        {"indicator_key": entry["indicator"], "indicator": entry["label"], "family": entry["family"]} for entry in refined]
    table = pd.DataFrame({"baseline_kg": baseline.stack(), "delta_kg": delta.stack()}).reset_index()
    table = table.rename(columns={table.columns[2]: "indicator_key"}).merge(pd.DataFrame(method_rows), validate="many_to_one")
    table["alternative_kg"] = table.baseline_kg + table.delta_kg
    if not np.isfinite(table[["baseline_kg", "alternative_kg", "delta_kg"]].to_numpy()).all():
        raise ValueError("Nonfinite sensitivity scores")
    table.insert(0, "scenario", scenario)
    table.drop(columns="indicator_key").to_csv(output / "annual_scores.csv", index=False)
    edits.to_csv(output / "substitutions.csv.gz", index=False)
    report = {"scenario": scenario, "cases": cases,
              "score_scope": "pv_module_treatment" if pv_treatment else "construction",
              "annual_scores": len(table), "reference_reconciled": True, "editions": validation,
              "interpolation_fallbacks": plan.basis.eq("source edition fallback").sum().item(),
              "input_sha256": {path.name: sha256(path) for path in
                               (LEDGER, COHORTS, CATALOGUE, CONFIG, BUILD, CONSTRUCTION, RETIREMENT, MAPPING, REFINED,
                                PACK_HARDWARE, ARCHIVE_MANIFEST)}}
    (output / "validation.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--solver-python", type=Path, required=True)
    parser.add_argument("--pv-treatment", action="store_true", help="Compare scheduled module treatment for both CdTe variants")
    parser.add_argument("--output", type=Path, help="Write alternative scoring results to this directory")
    parser.add_argument("--baseline-scores", type=Path, help="Directory of baseline lifecycle scores for reconciliation")
    args = parser.parse_args()
    output = args.output or OUTPUT / args.scenario
    if args.pv_treatment and args.output is None:
        output /= "pv_module_treatment"
    output.mkdir(parents=True, exist_ok=True)
    score_scenario(args.scenario, args.solver_python, output, args.pv_treatment, args.baseline_scores)


if __name__ == "__main__":
    main()
