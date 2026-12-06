"""Normalize first-build metal scores for each modeled STEM asset and scenario year."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path

import bw2data as bd
from bw2data.backends import ActivityDataset
from bw2calc import LCA
from edges.matrix_builders import build_technosphere_edges_matrix
from edges.utils import get_flow_matrix_positions
import numpy as np
import pandas as pd
import yaml

from dev.refined_metal_edges import characterize, independent_coefficients
from .component_sensitivity_solver import forward_scores
from .lifecycle_linear_solver import checked_solutions
from .lifecycle_score_interpolation import IDENTITY, interpolate_demands
from .score_lifecycle import EVENT, INVENTORY, REPO, RUN, load_demands, sha256
from .vehicle_pack_hardware import PackHardware


OUTPUT = RUN / "material_intensity_audit"
CROSSWALK = RUN / "construction_mapping/stem_construction_crosswalk.csv"
RATINGS = Path(__file__).with_name("construction_mapping.yaml")
REGISTRY = REPO / "results/stem_2026_11_24/refined_metals_oilroute_v6/method_registry.json"
UNIT_MAP = {"MWe": "kWe", "MWth": "kWth", "MWp": "kWp", "MWH2": "kW_H2_LHV", "MWfuel": "kW_fuel_LHV",
            "vehicle": "vehicle"}
EDGES_CONTROL = {"Aluminium", "Iron and steel alloys", "Copper", "Nickel", "Cobalt",
                 "Lithium", "Tantalum", "Iridium", "Neodymium"}
COHORT = ["scenario", "stem_variable", "equipment", "installation_year"]


def ratings():
    crosswalk = pd.read_csv(CROSSWALK)[["stem_variable", "equipment", "group", "reference_capacity_per_bundle",
                                        "capacity_basis", "mapping_status", "basis_and_limitations"]]
    crosswalk["unit_basis"] = crosswalk.capacity_basis.map(UNIT_MAP)
    crosswalk["basis_per_bundle"] = crosswalk.reference_capacity_per_bundle.where(
        crosswalk.capacity_basis.eq("vehicle"), crosswalk.reference_capacity_per_bundle * 1000)
    equipment = yaml.safe_load(RATINGS.read_text())["equipment"]
    # The pack-only LFP mapping documents a reference pack of 23.5 kWh / 203 kg.
    for name, recipe in equipment.items():
        if name.startswith("battery_") and name.endswith("_lfp"):
            pack, amount = next(iter(recipe["component_quantities"].items()))
            if "LFP" not in pack:
                raise ValueError(f"Unexpected storage recipe {name}")
            selected = crosswalk.equipment.eq(name)
            crosswalk.loc[selected, "unit_basis"] = "kWh_storage"
            crosswalk.loc[selected, "basis_per_bundle"] = amount * 23.5 / 203
    return crosswalk


def unit_scores(database, rows, methods, scenario, solver_python):
    codes = set(rows.code)
    source = {code: ident for code, ident in ActivityDataset.select(ActivityDataset.code, ActivityDataset.id)
              .where(ActivityDataset.database == database, ActivityDataset.code.in_(codes)).tuples()}
    if source.keys() != codes:
        raise ValueError(f"Unresolved construction demand codes in {database}")
    lca = LCA({next(iter(source.values())): 1})
    lca.load_lci_data()
    if lca.dicts.product != lca.dicts.activity:
        raise ValueError(f"Unaligned Brightway positions in {database}")
    nodes = {item["position"]: item for item in get_flow_matrix_positions(lca.dicts.activity)}
    lookup = {code: lca.dicts.product[node_id] for code, node_id in source.items()}
    matrix = lca.technosphere_matrix.tocsr().astype(np.float64)
    unity = np.ones(matrix.shape[0])
    inventory = build_technosphere_edges_matrix(matrix, unity)
    for code, name, product, location, unit in rows[["code", *IDENTITY]].drop_duplicates().itertuples(index=False):
        node = nodes[lookup[code]]
        if (name, product, location, unit) != tuple(node[field] for field in ("name", "reference product", "location", "unit")):
            raise ValueError(f"Changed supplier identity in {database}/{code}")
    kernels, external_direct, validated_edges = [], [], {}
    positions = np.array([lookup[code] for code in source])
    for method in methods:
        definition = method["definition"]
        factors = {item["product"]: item["factor"] for item in definition["products"]}
        if scenario == "SPS1_bas0" and "-2025-" in database and method["label"] in EDGES_CONTROL:
            with redirect_stdout(StringIO()):
                cf, _, audit = characterize(matrix, nodes, unity, definition, inventory=inventory)
            validated_edges[method["label"]] = audit["counted_edges"]
        else:
            cf = independent_coefficients(matrix, nodes, definition)
        kernels.append(np.asarray(cf.multiply(inventory).sum(axis=0)).ravel())
        external_direct.append([factors.get(nodes[pos]["reference product"], 0.0)
                                if nodes[pos]["unit"] == "kilogram" else 0.0 for pos in positions])
    # Check the aggregate, passenger-car construction, and two unit-product demands.
    check = np.zeros((matrix.shape[0], 4))
    indexes = rows.code.map(lookup).to_numpy()
    np.add.at(check[:, 0], indexes, rows.scheduled_amount.to_numpy())
    vehicle = rows.equipment.str.startswith("passenger car").to_numpy()
    np.add.at(check[:, 1], indexes[vehicle], rows.amount_per_bundle.to_numpy()[vehicle])
    check[positions[0], 2] = 1
    check[positions[-1], 3] = 1
    kernels = np.column_stack(kernels)
    matrix = matrix.tocsc()
    try:
        adjoint, verification = checked_solutions(matrix, kernels, check, solver_python)
        solution = adjoint[positions]
    except ValueError as exc:
        if not str(exc).startswith("Excessive adjoint or inventory backward error:"):
            raise
        # Sparse adjoint cancellation can fail the componentwise check. Use
        # the independent forward solver for every used supplier in this edition.
        solution, verification = forward_scores(matrix, kernels, positions, solver_python)
        verification["forward_only_reason"] = str(exc)
    values = solution + np.array(external_direct).T
    score = pd.DataFrame(values, columns=[item["label"] for item in methods])
    score.insert(0, "code", list(source))
    score.insert(0, "inventory_database", database)
    verification.update(database=database, suppliers=len(score), edges_rule_controls=validated_edges)
    return score, verification


def build(scenario, solver_python, output):
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    path = RUN / "maintenance/lifecycle/scores" / f"{scenario}_linear"
    release = json.loads((path / "validation.json").read_text())
    if release["scenario"] != scenario or not release["vehicle_pack_hardware"]:
        raise ValueError("Expected the verified battery hardware release.")
    rows = load_demands(scenario)
    rows = rows.loc[rows.included & rows.phase.eq("construction")].copy()
    rows, _, hardware = PackHardware().apply(rows, EVENT)
    if hardware != release["vehicle_pack_hardware"]:
        raise ValueError("The replicated vehicle hardware differs from the published scoring release.")
    source = rows.loc[rows.is_linked & ~rows.is_biosphere]
    editions = {row["year"]: row["database"] for row in catalogue["databases"]
                if row["scenario"] == scenario and row["database"] in set(source.inventory_database)}
    weighted, _, counts = interpolate_demands(rows, editions)
    linked = weighted.loc[weighted.is_linked & ~weighted.is_biosphere]
    registry = json.loads(REGISTRY.read_text())
    methods = [entry for entry in registry["methods"] if entry["family"] in {"Refined-metal inputs", "Alloy inputs"}]
    tables, audits = [], []
    for database, subset in linked.groupby("inventory_database", sort=True):
        table, audit = unit_scores(database, subset, methods, scenario, solver_python)
        tables.append(table)
        audits.append(audit)
        print(f"{database} checked {len(table)} first-build suppliers", flush=True)
    joined = linked.merge(pd.concat(tables), on=INVENTORY, validate="many_to_one")
    if len(joined) != len(linked):
        raise ValueError("Missing construction unit scores.")
    columns = [method["label"] for method in methods]
    scores = joined[EVENT].join(joined[columns].mul(joined.amount_per_bundle, axis=0))
    scores = scores.groupby(EVENT, sort=False, dropna=False)[columns].sum().reset_index()
    extract = pd.read_csv(path / "event_per_bundle_scores_wide.csv.gz")
    extract = extract.loc[extract.phase.eq("construction")].copy()
    extract.event_year = extract.event_year.astype("Int64")
    extraction = [field for field in extract if field.startswith("kg_per_bundle |") and not
                  field.endswith(("Copper, primary", "Copper, secondary"))]
    dimensions = extract[[*EVENT, "construction_bundles"]].merge(ratings(), on=["stem_variable", "equipment"],
                                                                 how="left", validate="many_to_one")
    if dimensions.basis_per_bundle.isna().any() or dimensions.basis_per_bundle.le(0).any():
        raise ValueError("Missing or invalid asset normalization.")
    component_keys = pd.MultiIndex.from_frame(linked[EVENT].drop_duplicates())
    scored_keys = pd.MultiIndex.from_frame(scores[EVENT])
    if len(component_keys.difference(scored_keys)) or len(scored_keys.difference(component_keys)):
        raise ValueError("Refined metal scores are missing technosphere events.")
    raw = [(scores, columns, {m["label"]: m["family"] for m in methods}),
           (extract, extraction, {c.split(" | ", 1)[1]: "RELICS extraction" for c in extraction})]
    result = []
    normalizers = dimensions.drop(columns=[field for field in EVENT if field not in COHORT]).drop_duplicates()
    if normalizers.duplicated(COHORT).any():
        raise ValueError("Conflicting cohort denominators.")
    for data, fields, families in raw:
        # Some signed construction corrections consist only of direct biosphere
        # flows, so they score for RELICS but have no refined-metal exchanges.
        totals = data.groupby(COHORT, dropna=False)[fields].sum().reset_index()
        table = normalizers.merge(totals, on=COHORT, validate="one_to_one", indicator=True)
        if not table["_merge"].eq("both").all() or len(totals) != len(normalizers):
            raise ValueError(f"Construction cohorts differ from the release for {scenario}")
        table = table.drop(columns="_merge").melt(
            id_vars=normalizers.columns.tolist(), value_vars=fields, var_name="indicator", value_name="kg_per_bundle")
        table.indicator = table.indicator.str.removeprefix("kg_per_bundle | ")
        table["method_family"] = table.indicator.map(families)
        table["kg_per_unit"] = table.kg_per_bundle / table.basis_per_bundle
        table["scheduled_kg"] = table.kg_per_bundle * table.construction_bundles
        if not np.isfinite(table.kg_per_unit.to_numpy()).all():
            raise ValueError("Nonfinite normalized intensities.")
        result.append(table)
    frame = pd.concat(result, ignore_index=True)
    frame.to_parquet(output / f"{scenario}.parquet", index=False)
    (output / f"{scenario}_validation.json").write_text(json.dumps({
        "scenario": scenario, "assets": int(dimensions.equipment.nunique()), "first_build_events": len(dimensions),
        "methods": {str(name): int(group.indicator.nunique()) for name, group in frame.groupby("method_family")},
        "project": catalogue["project"], "premise_revision": catalogue["premise_revision"],
        "interpolation": counts.to_dict("records"), "editions": audits,
        "inputs": {name.name: sha256(name) for name in (CROSSWALK, REGISTRY, path / "validation.json")},
    }, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--solver-python", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    build(args.scenario, args.solver_python, args.output)
