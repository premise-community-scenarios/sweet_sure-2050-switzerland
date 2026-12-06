"""Trace the four zero RELICS indicators to inventory providers and resource flows."""

import argparse
from collections import defaultdict
from contextlib import redirect_stdout
from csv import DictReader
import gzip
from io import StringIO
import json
from pathlib import Path

import bw2data as bd
from bw2calc import LCA
from edges.utils import get_flow_matrix_positions
import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import breadth_first_order

from .lifecycle_edges_methods import calculate_kernels, methods
from .lifecycle_linear_solver import checked_solutions
from .score_lifecycle import MAPPING, RUN


METALS = ("Beryllium", "Germanium", "Ruthenium", "Tungsten")
SCORES = RUN / "maintenance/lifecycle/scores"
SOURCE = "ecoinvent-3.12-cutoff"
BIOSPHERE = "ecoinvent-3.12-biosphere"


def reachable(graph, starts):
    """Traverse from several nodes using one temporary root."""
    if len(starts) == 0:
        return np.empty(0, dtype=int)
    size = graph.shape[0]
    root = sparse.csr_matrix((np.ones(len(starts)), (np.zeros(len(starts), dtype=int), starts)), shape=(1, size))
    network = sparse.bmat([[graph, None], [root, sparse.csr_matrix((1, 1))]], format="csr")
    return np.sort(breadth_first_order(network, size, directed=True, return_predecessors=False)[1:])


def endpoint_suppliers():
    demands = defaultdict(set)
    for folder in sorted(SCORES.glob("SPS*_linear")):
        with gzip.open(folder / "inventory_unit_scores.csv.gz", "rt", newline="") as stream:
            for row in DictReader(stream):
                if row["indicator"] not in METALS:
                    continue
                if float(row["score_per_reference_unit_kg"]) != 0:
                    raise ValueError(f"A reported zero changed: {folder.name}, {row['indicator']}, {row['code']}")
                if row["inventory_database"] != BIOSPHERE:
                    demands[row["inventory_database"]].add(row["code"])
    if len(demands) != 20:
        raise ValueError("Expected all 20 scored SPS database editions")
    return demands


def inspect_edition(database, codes, solver_python):
    node = next(iter(bd.Database(database)))
    db = LCA({node.id: 1})
    db.load_lci_data()
    if db.dicts.activity != db.dicts.product:
        raise ValueError(f"Unaligned product and activity indices in {database}")
    activities = get_flow_matrix_positions(db.dicts.activity)
    activities = {row["position"]: row for row in activities}
    flows = {row["position"]: {**row, "categories": tuple(row["categories"])}
             for row in get_flow_matrix_positions(db.dicts.biosphere)}
    biosphere = {flow.id: {"name": flow["name"], "categories": tuple(flow["categories"]), "unit": flow["unit"]}
                 for flow in bd.Database(BIOSPHERE)}
    definitions = [method for method in methods(MAPPING, biosphere) if method["indicator"] in METALS]
    matrix = db.technosphere_matrix.tocsc().astype(float)
    graph = matrix.tocsr(copy=True)
    graph.setdiag(0)
    graph.eliminate_zeros()
    endpoints = np.array(sorted(db.dicts.activity[bd.get_node(database=database, code=code).id]
                                for code in codes), dtype=int)
    upstream = reachable(graph.T.tocsr(), endpoints)
    reachable_scores = np.zeros(graph.shape[0], dtype=bool)
    reachable_scores[upstream] = True
    reachable_scores[endpoints] = True
    with redirect_stdout(StringIO()):
        kernels, method_counts = calculate_kernels(db, activities, flows, definitions)

    def describe(index):
        row = activities[index]
        return {field: row[field] for field in ("name", "reference product", "location", "unit")}

    details = {}
    targets = {}
    for idx, (definition, counts) in enumerate(zip(definitions, method_counts, strict=True)):
        metal = definition["indicator"]
        characterized = np.flatnonzero(kernels[:, idx])
        positions = [position for position, flow in flows.items()
                     if (flow["name"], flow["categories"]) in definition["flow_factors"]]
        raw = np.asarray(db.biosphere_matrix[positions].sum(axis=0)).ravel()
        np.testing.assert_allclose(kernels[:, idx], raw, rtol=1e-13, atol=0)
        if (reachable_scores[characterized]).any():
            raise ValueError(f"{metal} source activity is reachable in {database}")
        term = metal.lower()
        commodity = np.array([index for index, row in activities.items()
                              if term in row["reference product"].lower()], dtype=int)
        targets[metal] = commodity
        users = np.unique(graph[commodity, :].nonzero()[1])
        details[metal] = {
            **counts,
            "matching_flow": definition["flow_match_audit"],
            "characterized_activities": [dict(describe(i), direct_kg=float(raw[i])) for i in characterized],
            "named_commodity_activities": [describe(i) for i in commodity],
            "named_commodity_direct_consumers": [describe(i) for i in users],
            "reachable_characterized_activities": int(reachable_scores[characterized].sum()),
            "reachable_named_commodity_activities": int(reachable_scores[commodity].sum()),
        }
    result = {"database": database, "endpoint_suppliers": len(endpoints),
              "reachable_activities": int(reachable_scores.sum()), "indicators": details}
    if solver_python:
        controls = {metal: [index for index in targets[metal] if activities[index]["unit"] == "kilogram"]
                    for metal in METALS}
        positions = sorted(set(index for indices in controls.values() for index in indices))
        demands = np.zeros((matrix.shape[0], len(positions)))
        demands[positions, np.arange(len(positions))] = np.sign(matrix.diagonal()[positions])
        adjoint, validation = checked_solutions(matrix, kernels, demands, solver_python)
        scores = adjoint.T @ demands
        for idx, metal in enumerate(METALS):
            details[metal]["unit_controls"] = [
                dict(describe(i), score_kg=float(scores[idx, col]))
                for col, i in enumerate(positions) if i in controls[metal]
            ]
        result["unit_control_solver_validation"] = validation
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--solver-python", type=Path, required=True, help="Python with scikit-umfpack")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["source_project"], writable=False)
    source = inspect_edition(SOURCE, set(), args.solver_python)
    bd.projects.set_current(catalogue["project"], writable=False)
    editions = []
    for database, codes in sorted(endpoint_suppliers().items()):
        controls = args.solver_python if database.startswith(("stem-SPS4_bas0-2025-", "stem-SPS4_bas0-2050-")) else None
        editions.append(inspect_edition(database, codes, controls))
        print(f"Checked {database}: {len(codes)} endpoint suppliers", flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({
        "premise_revision": catalogue["premise_revision"], "source_project": catalogue["source_project"],
        "scenario_project": catalogue["project"], "source": source, "editions": editions,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
