"""Compare five Glans et al. non-cell pack inventories on the SPS1 2025 background."""

import argparse
from collections import defaultdict
from hashlib import file_digest
import json
from math import isclose
from pathlib import Path
import re
from zipfile import ZipFile

import bw2data as bd
from bw2calc import LCA
from edges.matrix_builders import build_technosphere_edges_matrix
from edges.utils import get_flow_matrix_positions
import numpy as np
from openpyxl import load_workbook

from audit_car_metals import REGISTRY, RELEASE, vehicle_nodes, write_csv
from audit_battery_tantalum import BATTERY
from compile_gliders import ARCHETYPES, OUTPUT, STEM_DATABASE, STEM_PROJECT
from dev.refined_metal_edges import characterize
from dev.stem_construction_metals.lifecycle_linear_solver import checked_solutions
from dev.stem_construction_metals.vehicle_pack_hardware import PackHardware, pack_purchases


DESIGNS = {
    "Porsche Taycan 2020": 3978,
    "Mercedes EQS 2021": 3982,
    "Tesla Model S 2021": 3984,
    "BYD Tang 2021": 3986,
    "Tesla Model Y AWD 2022": 3988,
}
PCB = "printed wiring board, surface mounted, unspecified, Pb free"
CONTROL = "electronics, for control units"
SUPPLEMENT_MD5 = "6824c1a06d8f65cb73c73480f75a9930"


def read_recipes(supplement):
    archive_dir = RELEASE / "toolchains"
    manifest = json.loads((archive_dir / "clic_archive.json").read_text())
    archive_path = archive_dir / manifest["filename"]
    with archive_path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != manifest["sha256"]:
            raise ValueError("Unexpected CLIC archive checksum.")
    with supplement.open("rb") as stream:
        if file_digest(stream, "md5").hexdigest() != SUPPLEMENT_MD5:
            raise ValueError("Unexpected Glans et al. workbook checksum.")
    workbook = load_workbook(supplement, read_only=True, data_only=True)
    records = {}
    with ZipFile(archive_path) as archive:
        datasets = {row["id"]: row for row in map(json.loads, archive.open("datasets.jsonl"))
                    if row["id"] in DESIGNS.values()}
        for row in map(json.loads, archive.open("versions.jsonl")):
            dataset_id = row["dataset_id"]
            if dataset_id not in datasets or row["semantic_version"] != "1.0.0" or row["status"] != "published":
                continue
            dataset = datasets[dataset_id]
            snapshot = row["inventory_snapshot"]
            if dataset_id in records or (row["background_version"], row["background_system_model"]) != ("3.12", "cutoff"):
                raise ValueError(f"Unexpected archive record for {dataset['slug']}.")
            records[dataset_id] = (dataset, snapshot)
    return records, workbook


def audit(output, supplement, solver_python):
    recipes, workbook = read_recipes(supplement)
    bd.projects.set_current(STEM_PROJECT)
    baseline = bd.get_node(database=STEM_DATABASE, name=BATTERY[0], product=BATTERY[1],
                           location=BATTERY[2], unit=BATTERY[3])
    lca = LCA({baseline.id: 1})
    lca.load_lci_data()
    if lca.dicts.activity != lca.dicts.product:
        raise ValueError("Unaligned activity and product positions.")
    nodes = {node["position"]: node for node in get_flow_matrix_positions(lca.dicts.activity)}
    lookup = defaultdict(list)
    for position, node in nodes.items():
        lookup[tuple(node[field] for field in ("name", "reference product", "location", "unit"))].append(position)
    matrix = lca.technosphere_matrix.tocsr().astype(np.float64)
    unit_supply = np.ones(matrix.shape[0])
    registry = json.loads(REGISTRY.read_text())
    (method,) = (row["definition"] for row in registry["methods"]
                 if row["family"] == "Refined-metal inputs" and row["label"] == "Tantalum")
    counted_products = {row["product"] for row in method["products"]}
    inventory = build_technosphere_edges_matrix(matrix, unit_supply)
    coefficients, _, _ = characterize(matrix, nodes, unit_supply, method, inventory=inventory)
    kernel = np.asarray(coefficients.multiply(inventory).sum(axis=0)).ravel()
    vehicles = vehicle_nodes(STEM_DATABASE)
    passenger_packs = [car for car in ARCHETYPES if car.label.endswith((" bev", " phev"))]
    hardware = PackHardware()
    demands = np.zeros((matrix.shape[0], len(DESIGNS) + 2 * len(passenger_packs)))
    rows = []
    sheet = workbook["LCI per kWh"]
    source_rows = list(sheet.values)
    workbook.close()
    board_row = next(row for row in source_rows if row[0] == "Printed circuit board (PCB)")
    capacity_row = next(row for row in source_rows if str(row[0]).startswith("Cell capacity (specified)"))
    mass_row = next(row for row in source_rows if row[0] == "Sum rest-of-pack (excluding cells)")
    for column, (design, dataset_id) in enumerate(DESIGNS.items()):
        dataset, snapshot = recipes[dataset_id]
        capacity = float(re.search(r"Specified/measured capacity: ([0-9.]+)/", snapshot["comment"])[1])
        hardware_mass = float(re.search(r"Disclosed foreground mass represented here: ([0-9.]+) kg", snapshot["comment"])[1])
        exchanges = snapshot["exchanges"]
        production = [item for item in exchanges if item["type"] == "production"]
        if len(production) != 1 or production[0]["amount"] != 1 or production[0]["unit"] != "kilowatt hour":
            raise ValueError(f"Unexpected reference exchange for {design}.")
        components = defaultdict(float)
        for item in exchanges:
            if item["type"] == "production":
                continue
            identity = tuple(item[field] for field in ("name", "reference product", "location", "unit"))
            if item["type"] != "technosphere" or identity[1] in counted_products or item["amount"] <= 0:
                raise ValueError(f"Foreground exchange requires explicit characterization: {identity}")
            matches = lookup[identity]
            if len(matches) != 1:
                raise ValueError(f"{len(matches)} supplier matches for {identity} in {design}")
            (position,) = matches
            demands[position, column] += item["amount"]
            components[position] += item["amount"]
        pcb_mass = sum(amount for pos, amount in components.items() if nodes[pos]["reference product"] == PCB)
        # The worksheet anonymizes designs. Their nominal capacities are unique.
        (source_column,) = (i for i, value in enumerate(capacity_row) if value == capacity)
        if not isclose(pcb_mass, board_row[source_column], rel_tol=1e-7):
            raise ValueError(f"CLIC PCB amount differs from the source workbook for {design}.")
        if not isclose(hardware_mass, mass_row[source_column], rel_tol=1e-7):
            raise ValueError(f"CLIC non-cell mass differs from the source workbook for {design}.")
        rows.append((design, dataset["slug"], capacity, hardware_mass, pcb_mass, components))
    pilots = []
    for i, car in enumerate(passenger_packs):
        (pack, mass), = pack_purchases(vehicles[car.vehicle], 1, hardware.chemistry)
        changes, metadata = hardware.changes(pack, mass, hardware.chemistry)
        column = len(DESIGNS) + 2 * i
        demands[lca.dicts.product[pack.id], column:column + 2] = mass
        for provider, delta in changes:
            demands[lca.dicts.product[provider.id], column + 1] += delta
        pilots.append((car.label, metadata, column))
    adjoint, numerical = checked_solutions(matrix.tocsc(), kernel[:, None], demands, solver_python)
    scores = adjoint[:, 0]
    summary = []
    for design, slug, capacity, hardware_mass, pcb_mass, components in rows:
        totals = defaultdict(float)
        for position, amount in components.items():
            product = nodes[position]["reference product"]
            group = product if product in {PCB, CONTROL} else "other inputs"
            totals[group] += scores[position] * amount * 1000
        total = sum(totals.values())
        summary.append((design, f"https://clic.psi.ch/datasets/{slug}/versions/1.0.0/", capacity,
                        hardware_mass, pcb_mass, len(components), totals[PCB], totals[CONTROL], totals["other inputs"],
                        total, total * capacity))
    write_csv(output / "pack_teardown_tantalum.csv",
              ("design", "clic_record", "nominal_pack_kwh", "noncell_mass_kg_per_kwh", "pcb_kg_per_kwh",
               "unique_exact_supplier_links", "pcb_refined_ta_g_per_kwh", "control_electronics_refined_ta_g_per_kwh",
               "other_refined_ta_g_per_kwh", "noncell_refined_ta_g_per_kwh", "noncell_refined_ta_g_per_pack"), summary)
    checked = scores @ demands * 1000
    write_csv(output / "pack_hardware_before_after.csv",
              ("archetype", "hardware", "nominal_kwh", "retained_cell_kg", "legacy_refined_ta_g_per_pack",
               "revised_refined_ta_g_per_pack"),
              [(label, metadata["design"], metadata["nominal_kwh"], metadata["retained_cell_kg"],
                checked[column], checked[column + 1]) for label, metadata, column in pilots])
    print(json.dumps(numerical, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--supplement", type=Path, required=True)
    parser.add_argument("--solver-python", type=Path, required=True)
    args = parser.parse_args()
    audit(args.output, args.supplement, args.solver_python)
