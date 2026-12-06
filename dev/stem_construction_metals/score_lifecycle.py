"""Score the signed STEM lifecycle event ledger with Edges RELICS methods."""

import argparse
from collections import Counter
from contextlib import redirect_stdout
from hashlib import file_digest
from importlib.metadata import version
import json
import os
from pathlib import Path

import bw2data as bd
from bw2calc import LCA
from bw2data.backends import ActivityDataset
from edges.utils import get_flow_matrix_positions
import numpy as np
import pandas as pd

from .lifecycle_edges_methods import calculate_kernels, methods
from .lifecycle_linear_solver import checked_solutions
from .lifecycle_score_interpolation import interpolate_demands, verify_reference_directions
from .vehicle_pack_hardware import ARCHIVE_MANIFEST, CONFIG as PACK_HARDWARE, CAPACITY as PACK_CAPACITY, PackHardware


REPO = Path(__file__).resolve().parents[2]
RUN = REPO / "results/stem_construction_metals"
LEDGER = RUN / "maintenance/lifecycle/lifecycle_demands.csv.gz"
COHORTS = RUN / "end_of_life/retirement_cohorts.csv"
MAPPING = REPO / "configuration_file/relics_mapping.yaml"
EVENT = ["scenario", "stem_variable", "equipment", "installation_year", "event_year", "phase", "case_id", "status"]
COHORT = ["scenario", "stem_variable", "installation_year"]
INVENTORY = ["inventory_database", "code"]
PHASES = ("construction", "maintenance", "end_of_life")


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def load_demands(scenario):
    use = EVENT + ["design_database", "inventory_role", "name", "product", "location", "unit", "code",
                   "biosphere_database", "demand_per_bundle", "demand"]
    chunks = pd.read_csv(LEDGER, chunksize=100_000, usecols=use, keep_default_na=False,
                         dtype={field: str for field in ("code", "demand", "demand_per_bundle", "event_year")})
    rows = pd.concat([chunk.loc[chunk.scenario.eq(scenario)] for chunk in chunks], ignore_index=True)
    rows["event_year"] = pd.to_numeric(rows.event_year).astype("Int64")
    cohort = pd.read_csv(COHORTS).query("scenario == @scenario")[COHORT + ["construction_bundles", "annual_unit",
                                                                          "annual_additions"]]
    if rows.empty or cohort.empty:
        raise ValueError(f"No lifecycle ledger for {scenario}")
    rows = rows.merge(cohort, on=COHORT, validate="many_to_one", how="left", indicator=True)
    if not rows["_merge"].eq("both").all():
        raise ValueError("A lifecycle row has no installation cohort")
    rows = rows.drop(columns="_merge")
    rows["included"] = rows.status.isin(["modeled", "undated"])
    rows["is_biosphere"] = rows.inventory_role.eq("direct_emission")
    rows["is_linked"] = rows.demand.ne("") | rows.is_biosphere
    rows["inventory_database"] = rows.biosphere_database.where(rows.is_biosphere, rows.design_database)
    rows["scheduled_amount"] = pd.to_numeric(rows.demand).fillna(0)
    rows["amount_per_bundle"] = pd.to_numeric(rows.demand_per_bundle).fillna(0)
    mask = rows.is_biosphere
    rows.loc[mask, "scheduled_amount"] = rows.loc[mask, "amount_per_bundle"] * rows.loc[mask, "construction_bundles"]
    check = rows.loc[rows.is_linked]
    if not check.code.ne("").all() or not np.allclose(check.scheduled_amount,
                                                        check.amount_per_bundle * check.construction_bundles,
                                                        rtol=1e-10, atol=0):
        raise ValueError("Signed demands do not reconcile to the reference bundles")
    if not rows.loc[rows.status.eq("undated"), "event_year"].isna().all():
        raise ValueError("An undated row has a calendar year")
    if rows.loc[rows.status.eq("modeled"), "event_year"].isna().any():
        raise ValueError("A base-case row has no calendar year")
    if set(rows.phase) != set(PHASES):
        raise ValueError(f"Incomplete lifecycle phases for {scenario}")
    return rows


def checks(demands, phase, position, signs, n):
    test = np.zeros((n, len(PHASES) + 2))
    for column, name in enumerate(PHASES):
        np.add.at(test[:, column], position[phase.eq(name)], demands[phase.eq(name)])
    production, = position[signs > 0][:1]
    treatment, = position[signs < 0][:1]
    test[production, -2] = 1
    test[treatment, -1] = -1
    return test


def verify_identity(identity, metadata):
    fields = {"name": "name", "product": "reference product", "location": "location", "unit": "unit"}
    for column, label in fields.items():
        expected = metadata.get(label) or ""
        if identity[column] != expected:
            raise ValueError(f"Supplier metadata mismatch for {identity['code']}/{column}: "
                             f"{identity[column]} versus {expected}")


def edition_scores(database, demands, definitions, solver_python, log, source_demands=None):
    codes = dict(ActivityDataset.select(ActivityDataset.code, ActivityDataset.id)
                 .where(ActivityDataset.database == database).tuples().iterator())
    first_code = demands.code.iloc[0]
    lca = LCA({codes[first_code]: 1})
    lca.load_lci_data()
    if lca.dicts.activity != lca.dicts.product:
        raise ValueError(f"Cannot interpret copper consumption edges on unaligned product/activity indices in {database}")
    activities = {row["position"]: row for row in get_flow_matrix_positions(lca.dicts.activity)}
    flows = {row["position"]: {**row, "categories": tuple(row["categories"])}
             for row in get_flow_matrix_positions(lca.dicts.biosphere)}
    matrix = lca.technosphere_matrix.tocsc().astype(np.float64)
    positions = np.array([lca.dicts.product[codes[code]] for code in demands.code])
    fields = ["code", "name", "product", "location", "unit"]
    identities = [demands[fields]]
    if source_demands is not None:
        identities.append(source_demands[fields])
    unique = pd.concat(identities, ignore_index=True).drop_duplicates()
    if unique.code.duplicated().any():
        raise ValueError(f"Conflicting ledger identities in {database}")
    selected = np.array([lca.dicts.product[codes[code]] for code in unique.code])
    for position, row in zip(selected, unique.to_dict("records"), strict=True):
        verify_identity(row, activities[position])
    signs = np.sign(matrix.diagonal())
    if not np.isin(signs[selected], [-1, 1]).all():
        raise ValueError(f"Missing signed reference products in {database}")
    with redirect_stdout(log):
        kernels, method_audit = calculate_kernels(lca, activities, flows, definitions)
    check = checks(demands.scheduled_amount.to_numpy(), demands.phase, positions, signs[positions], matrix.shape[0])
    adjoint, validation = checked_solutions(matrix, kernels, check, solver_python)
    columns = [method["indicator"] for method in definitions]
    unit = unique.assign(inventory_database=database, reference_direction=signs[selected].astype(int))
    unit[columns] = adjoint[selected] * signs[selected, None]
    validation.update({"database": database, "activity_count": len(activities), "biosphere_count": len(flows),
                       "scored_supplier_count": len(unit), "negative_reference_suppliers": int((signs[selected] < 0).sum()),
                       "checked_functional_units": list(PHASES) + ["unit production", "unit waste treatment"],
                       "method_edge_counts": method_audit})
    return unit, validation


def biosphere_scores(rows, flows, definitions):
    unique = rows[[*INVENTORY, "name", "unit", "location", "product"]].drop_duplicates()
    if unique.duplicated(INVENTORY).any():
        raise ValueError("Conflicting biosphere identities")
    amounts = []
    for row in unique.to_dict("records"):
        flow = flows[row["inventory_database"], row["code"]]
        if row["name"] != flow["name"] or row["unit"] != flow["unit"]:
            raise ValueError(f"Biosphere metadata mismatch for {row['code']}")
        identity = (flow["name"], flow["categories"])
        amounts.append([method.get("flow_factors", {}).get(identity, 0.) for method in definitions])
    unique = unique.assign(reference_direction=1)
    unique[[method["indicator"] for method in definitions]] = amounts
    return unique


def write_events(rows, scores, method_table, output):
    indicators = method_table.indicator.tolist()
    context = ["construction_bundles", "annual_additions", "annual_unit"]
    sizes = rows.loc[rows.included, EVENT + context].drop_duplicates()
    if sizes.duplicated(EVENT).any():
        raise ValueError("Inconsistent event quantity metadata")
    linked = rows.loc[rows.included & rows.is_linked].merge(scores[[*INVENTORY, "reference_direction", *indicators]],
                                                          on=INVENTORY, how="left", validate="many_to_one")
    if linked.reference_direction.isna().any():
        missing = linked.loc[linked.reference_direction.isna(), INVENTORY].drop_duplicates()
        raise ValueError(f"Missing unit scores for {missing.to_dict('records')[:10]}")
    per_bundle = linked[indicators].mul(linked.amount_per_bundle * linked.reference_direction, axis=0)
    scaled = linked[indicators].mul(linked.scheduled_amount * linked.reference_direction, axis=0)
    event_ids = linked.groupby(EVENT, sort=False, dropna=False).ngroup()
    existing = linked.assign(group=event_ids)[["group", *EVENT]].drop_duplicates().set_index("group")
    by_event = per_bundle.groupby(event_ids).sum().join(existing).reset_index(drop=True)
    event_scores = sizes.merge(by_event, on=EVENT, validate="one_to_one", how="left")
    event_scores[indicators] = event_scores[indicators].fillna(0)
    observed = event_scores[indicators].mul(event_scores.construction_bundles, axis=0).sum().to_numpy()
    expected = scaled.sum().to_numpy()
    absolute = scaled.abs().sum().to_numpy()
    if not np.isfinite(observed).all() or not np.all(np.abs(observed - expected) <= 1e-10 * absolute + 1e-24):
        raise ValueError("Per-unit event scores multiplied by scheduled bundles do not reconcile to supplier results")
    long = event_scores.melt(id_vars=EVENT + context, value_vars=indicators, var_name="indicator",
                             value_name="score_per_construction_bundle_kg")
    long = long.merge(method_table, on="indicator", validate="many_to_one")
    long["scheduled_score_kg"] = long.score_per_construction_bundle_kg * long.construction_bundles
    long.sort_values(["event_year", "phase", "equipment", "installation_year", "case_id", "indicator"], inplace=True)
    long.to_parquet(output / "event_scores.parquet", index=False, compression="zstd")
    long.to_csv(output / "event_scores.csv.gz", index=False, compression="gzip")
    annual_fields = ["event_year", "phase", "method_family", "indicator", "unit"]
    dated = long.loc[long.event_year.notna()]
    annual = dated.groupby(annual_fields, sort=True, observed=True).scheduled_score_kg.sum().reset_index()
    annual.to_csv(output / "annual_phase_totals.csv", index=False)
    undated = long.loc[long.event_year.isna()].groupby(annual_fields[1:], sort=True).scheduled_score_kg.sum().reset_index()
    undated.to_csv(output / "undated_maintenance_totals.csv", index=False)
    totals = long.assign(period=np.select([long.event_year.isna().to_numpy(dtype=bool), long.event_year.fillna(0).gt(2050).to_numpy(dtype=bool)],
                                         ["undated", "after 2050"], default="2025–2050"))
    totals.groupby(["period", *annual_fields[1:]], sort=True).scheduled_score_kg.sum().reset_index().to_csv(
        output / "period_phase_totals.csv", index=False)
    # Export one table row per cohort event for spreadsheet inspection. The
    # long Parquet has the same data with one indicator per row.
    event_scores.rename(columns={name: f"kg_per_bundle | {name}" for name in indicators}).to_csv(
        output / "event_per_bundle_scores_wide.csv.gz", index=False, compression="gzip")
    scaled_events = event_scores[EVENT + context].join(event_scores[indicators].mul(event_scores.construction_bundles, axis=0))
    scaled_events.rename(columns={name: f"scheduled_kg | {name}" for name in indicators}).to_csv(
        output / "event_scheduled_scores_wide.csv.gz", index=False, compression="gzip")
    return {"event_groups": len(sizes), "event_indicator_rows": len(long), "scoring_exchange_rows": len(linked),
            "first_event_year": int(dated.event_year.min()), "last_event_year": int(dated.event_year.max()),
            "maximum_scaling_error_kg": float(np.max(np.abs(observed - expected))),
            "undated_event_groups": int(sizes.event_year.isna().sum())}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="SPS1_bas0")
    parser.add_argument("--solver-python", type=Path, help="Python executable with scikit-umfpack")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--linear", action="store_true", help="Interpolate unit scores by calendar event year")
    parser.add_argument("--legacy-pack-hardware", action="store_true", help="Reproduce the original vehicle battery hardware")
    parser.add_argument("--material-corrections", type=Path, help="Apply the approved scenario correction ledger")
    args = parser.parse_args()
    directory = args.scenario + ("_linear" if args.linear else "")
    if args.legacy_pack_hardware:
        directory += "_legacy_pack"
    output = (args.output or RUN / "maintenance/lifecycle/scores" / directory).resolve()
    output.mkdir(parents=True, exist_ok=True)
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    rows = load_demands(args.scenario)
    hardware_audit = []
    if not args.legacy_pack_hardware:
        rows, amendment, hardware_audit = PackHardware().apply(rows, EVENT)
        amendment.assign(demand_per_bundle=amendment.amount_per_bundle)[
            [*EVENT, "design_database", "inventory_role", "code", "demand_per_bundle"]
        ].to_csv(output / "vehicle_pack_hardware_deltas.csv.gz", index=False, compression="gzip")
    corrections = {}
    if args.material_corrections:
        amendment = pd.read_parquet(args.material_corrections)
        metadata = ["construction_bundles", "annual_additions", "annual_unit", "design_database"]
        matching = rows.loc[rows.included, EVENT + metadata].drop_duplicates()
        matched = amendment[EVENT + metadata].drop_duplicates().merge(matching, on=EVENT + metadata, how="left",
                                                                        indicator=True, validate="one_to_one")
        if (amendment.empty or not matched["_merge"].eq("both").all() or not amendment.included.all()
                or not amendment.is_linked.all() or amendment.is_biosphere.any()
                or not amendment.inventory_role.eq("material_correction").all()):
            raise ValueError("Material corrections differ from the baseline cohort events")
        np.testing.assert_allclose(amendment.scheduled_amount,
                                   amendment.amount_per_bundle * amendment.construction_bundles, rtol=1e-12, atol=0)
        corrections = {"source": str(args.material_corrections.resolve()), "sha256": sha256(args.material_corrections),
                       "rows": len(amendment), "designs": int(amendment.equipment.nunique())}
        amendment[[*EVENT, "design_database", "inventory_role", "code", "demand_per_bundle"]].to_csv(
            output / "material_correction_deltas.csv.gz", index=False, compression="gzip")
        rows = pd.concat([rows, amendment[rows.columns]], ignore_index=True)
    scored = rows.loc[rows.included & rows.is_linked]
    bio_names = {db for entry in catalogue["databases"] for db in entry["dependencies"] if entry["scenario"] == args.scenario}
    biosphere = {(node.key[0], node.key[1]): {"name": node["name"], "unit": node["unit"],
                                               "categories": tuple(node["categories"])}
                 for db in sorted(bio_names) for node in bd.Database(db)}
    definitions = list(methods(MAPPING, biosphere))
    method_table = pd.DataFrame([{field: m[field] for field in ("indicator", "method_family", "unit")}
                                 for m in definitions])
    scores, audits = [], []
    source_tech = scored.loc[~scored.is_biosphere]
    editions = {entry["year"]: entry["database"] for entry in catalogue["databases"]
                if entry["scenario"] == args.scenario and entry["database"] in set(source_tech.inventory_database)}
    schedule, plan, interpolation_counts = (interpolate_demands(rows, editions) if args.linear else (rows, None, None))
    tech = schedule.loc[schedule.included & schedule.is_linked & ~schedule.is_biosphere]
    source_rows = dict(tuple(source_tech.groupby("inventory_database", sort=False))) if args.linear else {}
    with (output / "edges_engine.log").open("w", encoding="utf-8") as log:
        for database, subset in tech.groupby("inventory_database", sort=True):
            print(f"Scoring {database} with {len(definitions)} Edges methods", flush=True)
            unit, audit = edition_scores(database, subset, definitions, args.solver_python, log, source_rows.get(database))
            scores.append(unit)
            audits.append(audit)
    scores.append(biosphere_scores(scored.loc[scored.is_biosphere], biosphere, definitions))
    unit_scores = pd.concat(scores, ignore_index=True)
    if args.linear:
        verify_reference_directions(plan, unit_scores)
        plan.to_csv(output / "interpolation_weights.csv.gz", index=False, compression="gzip")
        interpolation_counts.to_csv(output / "interpolation_coverage.csv", index=False)
    indicators = method_table.indicator.tolist()
    unit_long = unit_scores.melt(id_vars=[column for column in unit_scores if column not in indicators],
                                 value_vars=indicators, var_name="indicator", value_name="score_per_reference_unit_kg")
    unit_long.merge(method_table.rename(columns={"unit": "indicator_unit"}), on="indicator", validate="many_to_one").to_csv(
        output / "inventory_unit_scores.csv.gz", index=False, compression="gzip")
    summary = write_events(schedule, unit_scores, method_table, output)
    counts = rows.groupby(["status", "phase", "included", "is_linked"]).size().rename("rows").reset_index()
    counts.to_csv(output / "inventory_coverage.csv", index=False)
    write_json(output / "method_registry.json", [{key: value for key, value in m.items() if key != "flow_factors"} for m in definitions])
    inputs = (LEDGER, COHORTS, MAPPING)
    if not args.legacy_pack_hardware:
        inputs += (PACK_HARDWARE, PACK_CAPACITY, ARCHIVE_MANIFEST)
    write_json(output / "validation.json", {"scenario": args.scenario, "brightway_project": catalogue["project"],
               "premise_revision": catalogue["premise_revision"], "ecoinvent_version": "3.12", "system_model": "cutoff",
               "editions": audits, "methods": dict(Counter(method_table.method_family)), "inventory_independent_units": len(unit_scores),
               "score_timing": "linear event-year interpolation" if args.linear else "ledger edition",
               "vehicle_pack_hardware": hardware_audit, "material_corrections": corrections,
               "interpolation_backgrounds": editions if args.linear else {},
               "interpolation_coverage": interpolation_counts.to_dict("records") if args.linear else [],
               "installation_cohorts": len(rows[COHORT].drop_duplicates()), "versions": {p: version(p) for p in ("edges", "bw2calc", "bw2data", "numpy", "scipy")},
               "solver_python": str(args.solver_python or os.sys.executable), "input_sha256": {str(p.relative_to(REPO)): sha256(p) for p in inputs},
               "output_sha256": {p.name: sha256(p) for p in sorted(output.glob("*")) if p.suffix in (".gz", ".csv", ".parquet")}, **summary})
    print(f"Completed {args.scenario}. {summary['event_groups']:,} event groups. {output}", flush=True)


if __name__ == "__main__":
    main()
