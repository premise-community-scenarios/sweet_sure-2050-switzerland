"""Decompose the refined tantalum score of the SPS1 2025 large BEV battery."""

import argparse
import json
from math import fsum, isclose
from pathlib import Path

import bw2data as bd
from bw2calc import LCA
from edges.matrix_builders import build_technosphere_edges_matrix
from edges.utils import get_flow_matrix_positions
import numpy as np

from audit_car_metals import REGISTRY, supplier, vehicle_nodes, write_csv
from compile_gliders import ARCHETYPES, OUTPUT, STEM_DATABASE, STEM_PROJECT
from dev.refined_metal_edges import characterize
from dev.stem_construction_metals.lifecycle_linear_solver import checked_solutions


BATTERY = ("market for battery, Li-ion, NMC622, rechargeable",
           "battery, Li-ion, NMC622, rechargeable", "GLO", "kilogram")
PACKAGING = "battery module packaging, Li-ion"
PASSIVES = "electronic component, passive, unspecified"
CELLS = "battery cell, Li-ion, NMC622"
BMS = "battery management system, for Li-ion battery"


def audit(output, solver_python):
    bd.projects.set_current(STEM_PROJECT)
    car = next(car for car in ARCHETYPES if car.label == "large bev")
    battery, mass = supplier(vehicle_nodes(STEM_DATABASE)[car.vehicle], BATTERY)
    lca = LCA({battery.id: mass})
    lca.load_lci_data()
    positions = lca.dicts.product
    if positions != lca.dicts.activity:
        raise ValueError("Unaligned activity and product positions.")
    nodes = {node["position"]: node for node in get_flow_matrix_positions(lca.dicts.activity)}
    matrix = lca.technosphere_matrix.tocsr().astype(np.float64)
    unit_supply = np.ones(matrix.shape[0])
    registry = json.loads(REGISTRY.read_text())
    (method,) = (row["definition"] for row in registry["methods"]
                 if row["family"] == "Refined-metal inputs" and row["label"] == "Tantalum")
    inventory = build_technosphere_edges_matrix(matrix, unit_supply)
    coefficients, _, _ = characterize(matrix, nodes, unit_supply, method, inventory=inventory)
    kernel = np.asarray(coefficients.multiply(inventory).sum(axis=0)).ravel()
    columns = matrix.tocsc()
    demand = np.zeros((matrix.shape[0], 1))
    root = positions[battery.id]
    demand[root, 0] = mass
    adjoint, _ = checked_solutions(columns, kernel[:, None], demand, solver_python)
    scores = adjoint[:, 0]
    rows = []

    def split(parent, mass, path):
        """Attribute the score at an activity to its immediate supplier branches."""
        diagonal = columns[parent, parent]
        node = nodes[parent]
        branches = []
        column = columns[:, parent].tocoo()
        branch_total = 0.0
        for child, coefficient in zip(column.row, column.data, strict=True):
            if child == parent:
                continue
            provider = nodes[child]
            amount = -mass * coefficient / diagonal
            contribution = amount * scores[child] * 1000
            branch_total += contribution
            if contribution != 0:
                rows.append((path, node["name"], node["location"], provider["name"], provider["reference product"],
                             provider["location"], amount, provider["unit"], contribution))
            branches.append((child, amount))
        direct = mass * kernel[parent] / diagonal * 1000
        if direct:
            rows.append((path, node["name"], node["location"], "Direct characterized inputs",
                         "", "", mass, node["unit"], direct))
        if not isclose(fsum((branch_total, direct)), mass * scores[parent] * 1000, rel_tol=1e-9, abs_tol=1e-10):
            raise ValueError(f"Supplier branches do not reconcile for {node['name']}.")
        return branches

    for producer, produced in split(root, mass, "battery market"):
        if nodes[producer]["reference product"] != BATTERY[1]:
            continue
        for component, amount in split(producer, produced, "battery production"):
            product = nodes[component]["reference product"]
            if product in {PACKAGING, PASSIVES, CELLS, BMS}:
                for maker, made in split(component, amount, product):
                    if nodes[maker]["reference product"] == product:
                        split(maker, made, product + " production")

    write_csv(output / "battery_tantalum_breakdown.csv",
              ("scope", "consumer", "consumer_location", "supplier", "supplier_product",
               "supplier_location", "amount_per_battery", "supplier_unit", "refined_ta_g_per_battery"), rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--solver-python", type=Path, required=True)
    args = parser.parse_args()
    audit(args.output, args.solver_python)
