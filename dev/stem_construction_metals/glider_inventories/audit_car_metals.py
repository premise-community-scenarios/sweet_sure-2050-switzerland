"""Score whole-car refined inputs and trace the frozen BEV motor bill of materials."""

import argparse
import csv
from hashlib import sha256
from importlib.metadata import version
import json
from math import fsum, isclose
from pathlib import Path
import sys

import bw2data as bd
from bw2calc import LCA
from edges.matrix_builders import build_technosphere_edges_matrix
from edges.utils import get_flow_matrix_positions
import numpy as np

from compile_gliders import ARCHETYPES, CASES, LEGACY_MARKET, OUTPUT, ROOT, STEM_DATABASE, USED_GLIDER, key
from pilot_gliders import RELEASE, linked_workbooks

sys.path.insert(0, str(ROOT))
from dev.refined_metal_edges import characterize
from dev.stem_construction_metals.lifecycle_linear_solver import checked_solutions


REGISTRY = RELEASE / "refined_metals_oilroute_v6/method_registry.json"
MOTOR = ("traction powertrain production, permanent magnet motor",
         "traction powertrain, permanent magnet motor", "GLO", "kilogram")
MAGNET = ("permanent magnet production, neodymium-iron-boron, b3 grade",
          "permanent magnet, neodymium-iron-boron, B3 grade", "GLO", "kilogram")


def vehicle_nodes(database):
    return {
        (name, product, location, unit): bd.get_node(
            database=database, name=name, product=product, location=location, unit=unit
        )
        for name, product, location, unit in (car.vehicle for car in ARCHETYPES)
    }


def supplier(node, identity):
    (exchange,) = (exchange for exchange in node.technosphere() if key(exchange.input) == identity)
    return exchange.input, float(exchange["amount"])


def write_csv(path, header, rows):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def motor_audit(output, vehicles):
    rows = []
    for year in (2025, 2050):
        cars = vehicles if year == 2025 else vehicle_nodes(STEM_DATABASE.replace("-2025-", "-2050-"))
        for car in ARCHETYPES:
            if not car.label.endswith(" bev"):
                continue
            motor, motor_kg = supplier(cars[car.vehicle], MOTOR)
            magnet, magnet_share = supplier(motor, MAGNET)
            rows.append((year, car.label, "motor", *key(motor), 1, motor_kg))
            materials = []
            for exchange in motor.technosphere():
                identity = key(exchange.input)
                amount = float(exchange["amount"])
                # Metalworking is a service per kg of stock, separate from the stock itself.
                material = identity[3] == "kilogram" and not identity[1].startswith("metal working,")
                stage = "motor materials" if material else "motor services"
                rows.append((year, car.label, stage, *identity, amount, amount * motor_kg))
                if material:
                    materials.append(amount)
            bulk = fsum(materials)
            if not isclose(bulk, 1, abs_tol=1e-6):
                raise ValueError(f"Motor kilogram inputs sum to {bulk} for {car.label} {year}")
            for exchange in magnet.technosphere():
                amount = magnet_share * float(exchange["amount"])
                rows.append((year, car.label, "magnet inputs", *key(exchange.input), amount, amount * motor_kg))
    write_csv(output / "bev_motor_inventory.csv",
              ("year", "archetype", "stage", "supplier", "reference_product", "location", "unit",
               "amount_per_kg_motor", "amount_per_vehicle"), rows)


def score_vehicles(output, vehicles, added, background, baseline_retirement, solver_python):
    registry = json.loads(REGISTRY.read_text())
    methods = [method for method in registry["methods"] if method["family"] in {"Refined-metal inputs", "Alloy inputs"}]
    # Each workbook has its own temporary foreground. Include all three in the matrix.
    seeds = {node["database"]: node.id for node in added.values()}
    lca = LCA(dict.fromkeys(seeds.values(), 1))
    lca.load_lci_data()
    if lca.dicts.product != lca.dicts.activity:
        raise ValueError("Brightway product and activity positions differ.")
    positions = lca.dicts.product
    matrix = lca.technosphere_matrix.tocsr().astype(np.float64)
    nodes = {node["position"]: node for node in get_flow_matrix_positions(lca.dicts.activity)}
    global_rows = [i for i in range(matrix.shape[0])
                   if (nodes[i]["location"] or "").casefold() in {"glo", "world"}]
    unit_supply = np.ones(matrix.shape[0])
    inventory = build_technosphere_edges_matrix(matrix, unit_supply)
    kernels = []
    counts = {}
    for method in methods:
        coefficients, _, audit = characterize(
            matrix, nodes, unit_supply, method["definition"], inventory=inventory
        )
        weighted = coefficients.multiply(inventory).tocsr()
        kernels.extend((np.asarray(weighted.sum(axis=0)).ravel(),
                        np.asarray(weighted[global_rows].sum(axis=0)).ravel()))
        counts[method["label"]] = audit["counted_edges"]
    columns = ("legacy", *CASES)
    demands = np.zeros((matrix.shape[0], len(ARCHETYPES) * len(columns)))
    gliders = {item[0]: node for item, node in added.items() if item[0].startswith("passenger car glider production,")}
    removed = {}
    motors = {}
    counted_products = {product["product"] for method in methods for product in method["definition"]["products"]}
    for i, car in enumerate(ARCHETYPES):
        vehicle = vehicles[car.vehicle]
        original, mass = supplier(vehicle, LEGACY_MARKET)
        base = i * len(columns)
        demands[positions[vehicle.id], base:base + len(columns)] = 1
        removed[car.label] = []
        for exchange in vehicle.technosphere():
            if exchange["amount"] < 0:
                demands[positions[exchange.input.id], base:base + len(columns)] -= exchange["amount"]
                removed[car.label].append({"supplier": key(exchange.input), "amount": exchange["amount"]})
        demands[positions[background[USED_GLIDER].id], base] -= baseline_retirement * mass
        for j, case in enumerate(CASES, 1):
            glider = gliders[f"passenger car glider production, {car.label}, {case}"]
            if {original["reference product"], glider["reference product"]} & counted_products:
                raise ValueError("Glider substitution changes a characterized edge at the assembly.")
            demands[positions[original.id], base + j] = -mass
            demands[positions[glider.id], base + j] = 1
        if car.label.endswith(" bev"):
            motor, mass = supplier(vehicle, MOTOR)
            motors[car.label] = positions[motor.id], mass

    adjoint, verification = checked_solutions(matrix.tocsc(), np.column_stack(kernels), demands, solver_python)
    scores = (adjoint.T @ demands).reshape(len(methods), 2, len(ARCHETYPES), len(columns))
    rows = []
    for i, car in enumerate(ARCHETYPES):
        for j, method in enumerate(methods):
            motor = motors.get(car.label)
            motor_score = float(adjoint[motor[0], 2 * j] * motor[1]) if motor else None
            rows.append((car.label, car.size, method["family"], method["label"], method["unit"],
                         *scores[j, 0, i, :], scores[j, 1, i, columns.index("central")], motor_score))
    write_csv(output / "vehicle_metals.csv",
              ("archetype", "size", "indicator_family", "indicator", "unit",
               *(case + "_kg_per_car" for case in columns),
               "central_from_GLO_or_World_providers_kg_per_car", "bev_motor_supply_chain_kg_per_car"), rows)
    return {
        "brightway_database": STEM_DATABASE, "edges_version": version("edges"),
        "method_registry": str(REGISTRY.relative_to(ROOT)), "method_registry_sha256": sha256(REGISTRY.read_bytes()).hexdigest(),
        "unavailable_elements": registry["unavailable_elements"],
        "methods": len(methods), "vehicles": len(ARCHETYPES), "vehicle_layouts_scored": demands.shape[1],
        "independent_matching_edges": counts, "removed_direct_waste_exchanges": removed, "solver": verification,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--solver-python", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    with linked_workbooks(output) as (rebuilt, background, metadata):
        vehicles = vehicle_nodes(STEM_DATABASE)
        motor_audit(output, vehicles)
        audit = score_vehicles(output, vehicles, rebuilt, background, metadata["baseline_retirement_exchange"],
                               args.solver_python)
    audit["temporary_databases_deleted"] = metadata["temporary_databases_deleted"]
    (output / "vehicle_metals_validation.json").write_text(json.dumps(audit, indent=2) + "\n")


if __name__ == "__main__":
    main()
