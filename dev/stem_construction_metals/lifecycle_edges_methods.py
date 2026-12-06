"""Apply Edges RELICS rules to a Brightway inventory edition."""

from collections import Counter
from importlib import resources
import json
from types import SimpleNamespace

import numpy as np
from scipy import sparse
import yaml

from edges import EdgeLCIA
from edges.matrix_builders import build_technosphere_edges_matrix

from dev.indicator_methods import relics_methods


def methods(path, biosphere):
    identities = {tuple([flow["name"], *flow["categories"], flow["unit"]])
                  for flow in biosphere.values() if len(flow["categories"]) == 2}
    definitions, matches = relics_methods(yaml.safe_load(path.read_text()), identities)
    for method in definitions:
        title = method["name"][-1]
        factors = {(e["name"], tuple(e["categories"])): e["amount"] for e in method["exchanges"]}
        rules = [{"supplier": {"name": name, "categories": list(categories), "matrix": "biosphere",
                                "operator": "equals"},
                  "consumer": {"matrix": "technosphere"}, "value": value}
                 for (name, categories), value in factors.items()]
        yield {"indicator": title, "method_family": "RELICS extraction via Edges", "unit": "kg",
               "definition": {"name": f"RELICS extraction - {title}", "unit": "kg", "version": "1.0",
                              "strategies": ["map_exchanges"], "exchanges": rules},
               "flow_factors": factors, "flow_match_audit": next(r for r in matches if r["indicator"] == title)}
    for route in ("primary", "secondary"):
        filename = f"RELICS_copper_{route}.json"
        document = resources.files("edges").joinpath("data", filename).read_text()
        definition = json.loads(document)
        yield {"indicator": f"Copper, {route}", "method_family": "Edges bundled RELICS copper",
               "unit": "kg", "definition": definition, "method_asset": filename}


def copper_factors(definition, nodes):
    """Independently interpret the two bundled copper rules for validation."""
    factors = {}
    for rule in definition["exchanges"]:
        supplier = rule["supplier"]
        for index, node in nodes.items():
            name = node["name"].lower()
            token = supplier["name"].lower()
            matches = name.startswith(token) if supplier["operator"] == "startswith" else token in name
            if node["reference product"] != supplier["reference product"] or not matches:
                continue
            if any(word in name for word in supplier["excludes"]):
                continue
            if node["unit"] != "kilogram" or index in factors:
                raise ValueError(f"Unexpected copper supplier or overlap: {node}")
            factors[index] = float(rule["value"])
    return factors


def characterize(definition, tech, bio, activities, flows, factors, matrix_type):
    matrix = bio if matrix_type == "biosphere" else tech
    eligible = sorted(factors)
    sub = matrix[eligible].tocoo()
    indices = np.asarray(eligible, dtype=int)[sub.row]
    positions = {(int(i), int(j)) for i, j in zip(indices, sub.col, strict=True)}
    if not positions:
        return np.zeros(tech.shape[1]), {"mapped_edges": 0, "matched_active_suppliers": 0}
    suppliers, consumers = (set(items) for items in zip(*positions, strict=True))
    state = SimpleNamespace(technosphere_matrix=tech, inventory=bio)
    engine = EdgeLCIA(demand={}, method=definition, lca=state)
    is_bio = matrix_type == "biosphere"
    engine.biosphere_edges = positions if is_bio else set()
    engine.technosphere_edges = set() if is_bio else positions
    engine.biosphere_flows = [flows[i] for i in sorted(suppliers)] if is_bio else []
    selected_activities = consumers | (set() if is_bio else suppliers)
    engine.technosphere_flows = [activities[i] for i in sorted(selected_activities)]
    engine.position_to_technosphere_flows_lookup = {i: activities[i] for i in selected_activities}
    engine.reversed_activity = {i: i for i in selected_activities}
    engine.reversed_biosphere = {i: i for i in suppliers} if is_bio else {}
    engine.technosphere_flow_matrix = None if is_bio else tech
    engine._preprocess_lookups(
        restrict_supplier_positions_bio=suppliers if is_bio else set(),
        restrict_supplier_positions_tech=set() if is_bio else suppliers,
        restrict_consumer_positions=consumers,
    )
    engine.apply_strategies()
    if engine.duplicate_method_signature_groups:
        raise ValueError(f"Duplicate Edges coefficients in {definition['name']}")
    matched = engine.processed_biosphere_edges if is_bio else engine.processed_technosphere_edges
    if matched != positions:
        raise ValueError(f"Edges matching difference in {definition['name']}: {len(positions-matched)} missing, "
                         f"{len(matched-positions)} unexpected")
    engine.evaluate_cfs()
    engine.lcia()
    kernel = np.asarray(engine.characterized_inventory.sum(axis=0)).ravel()
    expected = np.asarray(matrix.T @ np.array([factors.get(i, 0.) for i in range(matrix.shape[0])])).ravel()
    if not np.allclose(kernel, expected, atol=1e-12, rtol=1e-12) or not np.isclose(kernel.sum(), engine.score):
        raise ValueError(f"Independent exchange-factor check failed for {definition['name']}")
    result = {"mapped_edges": len(positions), "matched_active_suppliers": len(suppliers)}
    if not is_bio:
        result["suppliers_by_reference_product"] = dict(Counter(activities[i]["reference product"] for i in suppliers))
    return kernel, result


def calculate_kernels(lca, activities, flows, definitions):
    raw = lca.technosphere_matrix.tocsr()
    tech = build_technosphere_edges_matrix(raw, np.ones(raw.shape[1]))
    tech.setdiag(0)
    tech.eliminate_zeros()
    bio = lca.biosphere_matrix.tocsr()
    kernels, audits = [], []
    for entry in definitions:
        definition = entry["definition"]
        if "flow_factors" in entry:
            factors = {index: entry["flow_factors"][key] for index, flow in flows.items()
                       if (key := (flow["name"], flow["categories"])) in entry["flow_factors"]}
            kernel, audit = characterize(definition, raw, bio, activities, flows, factors, "biosphere")
        else:
            factors = copper_factors(definition, activities)
            kernel, audit = characterize(definition, tech, bio, activities, flows, factors, "technosphere")
        kernels.append(kernel)
        audits.append({"indicator": entry["indicator"], **audit})
    return np.asarray(kernels).T, audits
