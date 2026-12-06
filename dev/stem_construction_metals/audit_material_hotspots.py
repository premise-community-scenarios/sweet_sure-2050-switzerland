"""Trace selected upstream construction scores through named supplier branches."""

import argparse
import json
from pathlib import Path

import bw2data as bd
import pandas as pd

from .material_intensity_audit import OUTPUT, REGISTRY, unit_scores
from .score_lifecycle import EVENT, RUN, load_demands
from .vehicle_pack_hardware import PackHardware


ASSETS = {
    "battery_central_lfp", "gas_boiler_residential", "pem_initial", "reservoir", "river",
    "passenger car, gasoline, medium, EURO-6d", "passenger car, battery electric, medium SUV",
    "passenger car, battery electric, large",
}
FOLLOW = {
    "glider lightweighting", "market for aluminium alloy, AlLi", "aluminium alloy production, AlLi",
    "market for glider, passenger car", "glider production, passenger car",
    "battery production, Li-ion, LFP, rechargeable",
}
METALS = {"Tantalum", "Silver", "Iron and steel alloys", "Copper", "Aluminium alloys", "Lithium",
          "Neodymium", "Cobalt", "Nickel"}


def walk(node, amount, database, depth=0, parent=None):
    yield parent or node, node, amount, depth
    if depth and (depth >= 4 or node["name"] not in FOLLOW):
        return
    for exchange in node.technosphere():
        supplier = exchange.input
        if exchange.amount and supplier["database"] == database:
            yield from walk(supplier, amount * exchange.amount, database, depth + 1, node)


def build(solver_python):
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    scenario = "SPS1_bas0"
    database, = [row["database"] for row in catalogue["databases"]
                 if row["scenario"] == scenario and row["year"] == 2025]
    rows = load_demands(scenario)
    rows = rows.loc[rows.included & rows.phase.eq("construction")]
    rows, _, _ = PackHardware().apply(rows, EVENT)
    rows = rows.loc[rows.inventory_database.eq(database) & rows.equipment.isin(ASSETS)
                    & rows.is_linked & ~rows.is_biosphere]
    rows = rows.loc[rows.event_year.eq(rows.groupby("equipment").event_year.transform("min"))]
    rows = rows.loc[rows.stem_variable.eq(rows.groupby("equipment").stem_variable.transform("min"))]
    if set(rows.equipment) != ASSETS:
        raise ValueError("Missing hotspot inventory in SPS1 2025")
    demands, unit_rows = [], {}
    for row in rows.itertuples(index=False):
        root = bd.get_node(database=database, code=row.code)
        for parent, node, amount, depth in walk(root, row.amount_per_bundle, database):
            unit_rows[node["code"]] = {
                "code": node["code"], "name": node["name"], "product": node["reference product"],
                "location": node["location"], "unit": node["unit"], "equipment": row.equipment,
                "scheduled_amount": 1.0, "amount_per_bundle": 1.0,
            }
            demands.append((row.equipment, root["name"], parent["name"], depth, node["name"],
                            node["reference product"], node["code"], node["unit"], amount))
    methods = [entry for entry in json.loads(REGISTRY.read_text())["methods"]
               if entry["label"] in METALS and entry["family"] in {"Refined-metal inputs", "Alloy inputs"}]
    scores, audit = unit_scores(database, pd.DataFrame(unit_rows.values()), methods, scenario, solver_python)
    frame = pd.DataFrame(demands, columns=("equipment", "root_activity", "from_activity", "depth", "activity_name",
                                          "reference_product", "code", "unit", "signed_amount_per_bundle"))
    frame = frame.merge(scores, on="code", validate="many_to_one")
    columns = sorted(METALS)
    frame[columns] = frame[columns].mul(frame.signed_amount_per_bundle, axis=0)
    frame.to_csv(OUTPUT / "selected_supplier_contributions.csv", index=False)
    (OUTPUT / "selected_supplier_contributions_validation.json").write_text(json.dumps(audit, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--solver-python", type=Path, required=True)
    build(parser.parse_args().solver_python)
