"""Verify the glider workbooks through Premise and an SPS1 2025 Brightway round-trip."""

import argparse
from collections import Counter
from contextlib import ExitStack, chdir, contextmanager
import csv
from hashlib import sha256
import json
from math import fsum, isclose
from pathlib import Path
import sys
from uuid import uuid4

import bw2data as bd
from bw2io import ExcelImporter

from compile_gliders import (
    ARCHETYPES, BASE_GLIDER, BIOSPHERE, CASES, LEGACY_BOARD, OUTPUT, ROOT, SOURCE, STEM_DATABASE, STEM_PROJECT,
    USED_GLIDER, key, market, one_exchange,
)


RELEASE = ROOT / "results/stem_2026_11_24"


def identity(activity):
    return activity["name"], activity.get("reference product", activity.get("product")), activity["location"], activity["unit"]


def workbooks(output):
    return [output / f"gliders_{case}.xlsx" for case in CASES]


def exchange_map(node):
    result = {}
    for exchange in node["exchanges"]:
        if exchange["type"] == "technosphere":
            provider = identity(exchange)
            if provider in result:
                raise ValueError(f"Duplicate exchange in {node['name']}: {provider}")
            result[provider] = exchange["amount"]
    return result


def validate_recipes(expected, datasets):
    counts = Counter()
    matches = {}
    needed = set(expected)
    needed.update(provider for node in expected.values() for provider in exchange_map(node))
    for node in datasets:
        if (item := identity(node)) in needed:
            counts[item] += 1
            if item in expected or item == BASE_GLIDER:
                matches[item] = node
    repeated = {item: counts[item] for item in needed if counts[item] != 1}
    if repeated:
        raise ValueError(f"Premise missing or non-unique glider activities/providers: {repeated}")
    for item, node in expected.items():
        actual = exchange_map(matches[item])
        goal = exchange_map(node)
        if actual.keys() != goal.keys():
            raise ValueError(f"Exchange relinking for {item}: {actual.keys() ^ goal.keys()}")
        for provider, amount in goal.items():
            if not isclose(actual[provider], amount, rel_tol=1e-10, abs_tol=1e-13):
                raise ValueError(f"Premise changed {item} -> {provider}: {actual[provider]} vs {amount}")
    inherited = exchange_map(matches[BASE_GLIDER])
    for item, dataset in expected.items():
        if item[0].startswith("glider structural baseline overlay, "):
            demands = exchange_map(dataset)
            for provider in (LEGACY_BOARD, USED_GLIDER):
                forward = demands[BASE_GLIDER] * inherited[provider]
                # Cached source exchanges may be stored as float32.
                if not isclose(forward, -demands[provider], rel_tol=1e-7, abs_tol=1e-13):
                    raise ValueError(f"Structural residual does not cancel {provider}: {forward} versus {-demands[provider]}")
    return {"foreground_activities": len(expected), "verified_provider_identities": len(needed),
            "technosphere_exchanges": sum(len(exchange_map(dataset)) for dataset in expected.values()),
            "missing_or_ambiguous_providers": 0}


def run_premise(output, pilot_dir, expected):
    import os

    sys.path.insert(0, str(ROOT / "dev/stem_construction_metals"))
    from build_brightway import iam_key

    bd.projects.set_current(SOURCE)
    archive = json.loads((RELEASE / "toolchains/clic_archive.json").read_text())
    archive_path = RELEASE / "toolchains" / archive["filename"]
    if sha256(archive_path.read_bytes()).hexdigest() != archive["sha256"]:
        raise ValueError("The offline CLIC archive differs from the SWEET-SURE freeze.")
    with chdir(pilot_dir):
        import premise
        from premise.utils import load_database

        inventory = [{"filepath": path, "ecoinvent version": "3.12"} for path in workbooks(output)]
        build = premise.NewDatabase(
            scenarios=[{"model": "remind", "pathway": "SSP2-PkBudg1000", "year": 2025}],
            source_db=SOURCE, source_version="3.12", source_type="brightway",
            system_model="cutoff", biosphere_name=BIOSPHERE, key=iam_key(),
            generate_reports=False, cleanup_expired_caches=False, additional_inventories=inventory,
            clic_options={"archive_path": str(archive_path), "offline": True, "freshness": "snapshot"},
        )
        build.update(["metals"])
        data = load_database(build.scenarios[0], [], load_metadata=True, warning=False)["database"]
        check = validate_recipes(expected, data)
        check.update({"premise_module": str(Path(premise.__file__).resolve()),
                      "premise_version": ".".join(map(str, premise.__version__)),
                      "premise_revision": os.environ.get("GLIDER_PREMISE_REVISION"),
                      "model": "remind", "pathway": "SSP2-PkBudg1000", "year": 2025,
                      "sectors": ["metals"], "scenario_database_size": len(data), "brightway_written": False})
        return check


def import_workbooks(output, cases=CASES):
    nodes = {}
    for case in cases:
        path = output / f"gliders_{case}.xlsx"
        importer = ExcelImporter(path)
        importer.apply_strategies()
        for activity in importer.data:
            item = identity(activity)
            if item in nodes:
                raise ValueError(f"Duplicate workbook activity: {item}")
            nodes[item] = activity
    return nodes


def roundtrip(expected):
    """Import in the frozen project then return the uniquely resolved endpoints."""
    bd.projects.set_current(STEM_PROJECT)
    background = bd.Database(STEM_DATABASE)
    keys = {provider for dataset in expected.values() for provider in exchange_map(dataset)} - expected.keys()
    found = {}
    for activity in background:
        if (item := key(activity)) in keys:
            if item in found:
                raise ValueError(f"Non-unique scenario supplier {item}")
            found[item] = activity
    if keys != found.keys():
        raise ValueError(f"Missing frozen-scenario providers: {keys - found.keys()}")
    baseline = found[BASE_GLIDER]
    desktop = one_exchange(baseline, LEGACY_BOARD)
    eol = one_exchange(baseline, USED_GLIDER)
    temporary = bd.Database(f"glider-pilot-{uuid4().hex[:12]}")
    prepared = {}
    for item, dataset in expected.items():
        node = dict(dataset, database=temporary.name)
        own_key = (temporary.name, node["code"])
        node["exchanges"] = []
        for original in dataset["exchanges"]:
            exchange = original.copy()
            if exchange["type"] == "production":
                exchange["input"] = own_key
            else:
                supplier = identity(exchange)
                if supplier in expected:
                    exchange["input"] = (temporary.name, expected[supplier]["code"])
                else:
                    exchange["input"] = found[supplier].key
            node["exchanges"].append(exchange)
        prepared[own_key] = node
    try:
        temporary.write(prepared, searchable=False)
        rebuilt = {key(activity): activity for activity in temporary}
        if rebuilt.keys() != expected.keys():
            raise ValueError("Brightway round-trip changed the set of activities.")
        for item, dataset in expected.items():
            after = {key(e.input): e["amount"] for e in rebuilt[item].technosphere()}
            if after != exchange_map(dataset):
                raise ValueError(f"Brightway round-trip changed exchanges for {item}.")
        metadata = {
            "project": STEM_PROJECT, "background": STEM_DATABASE, "temporary_database": temporary.name,
            "roundtrip_activities": len(rebuilt), "background_provider_count": len(found),
            "baseline_desktop_board_kg_per_kg_glider": desktop, "baseline_retirement_exchange": eol,
        }
        return temporary, rebuilt, found, metadata
    except Exception:
        if temporary.name in bd.databases:
            del bd.databases[temporary.name]
        raise


@contextmanager
def linked_workbooks(output):
    """Link each small workbook without reindexing or compacting the shared SQL file."""
    vacuum = bd.config.vacuum
    bd.config.vacuum = False
    databases = []
    rebuilt, background = {}, {}
    try:
        with ExitStack() as cleanup:
            for case in CASES:
                database, nodes, suppliers, metadata = roundtrip(import_workbooks(output, (case,)))
                cleanup.callback(bd.databases.__delitem__, database.name)
                databases.append(database.name)
                rebuilt.update(nodes)
                background.update(suppliers)
            metadata.pop("temporary_database")
            metadata.update(temporary_databases=databases, roundtrip_activities=len(rebuilt),
                            background_provider_count=len(background))
            yield rebuilt, background, metadata
        metadata["temporary_databases_deleted"] = all(name not in bd.databases for name in databases)
    finally:
        bd.config.vacuum = vacuum


def score_gliders(output, expected, nodes, background, solver_python):
    import numpy as np
    from bw2calc import LCA
    from edges.utils import get_flow_matrix_positions

    sys.path.insert(0, str(ROOT))
    from dev.stem_construction_metals.lifecycle_edges_methods import calculate_kernels, methods
    from dev.stem_construction_metals.lifecycle_linear_solver import checked_solutions

    biosphere = {flow.id: {"name": flow["name"], "categories": tuple(flow["categories"]),
                           "unit": flow["unit"]} for flow in bd.Database(BIOSPHERE)}
    indicators = {"Tantalum", "Copper", "Aluminium", "Tin", "Gold", "Silver"}
    definitions = [entry for entry in methods(ROOT / "configuration_file/relics_mapping.yaml", biosphere)
                   if entry["indicator"] in indicators]
    labels = [entry["indicator"] for entry in definitions]
    seeds = {node["database"]: node.id for node in nodes.values()}
    lca = LCA(dict.fromkeys(seeds.values(), 1))
    lca.load_lci_data()
    activities = {row["position"]: row for row in get_flow_matrix_positions(lca.dicts.activity)}
    flows = {row["position"]: {**row, "categories": tuple(row["categories"])}
             for row in get_flow_matrix_positions(lca.dicts.biosphere)}
    if lca.dicts.activity != lca.dicts.product:
        raise ValueError("Unaligned activity and product positions in the pilot matrix.")
    matrix = lca.technosphere_matrix.tocsc().astype(np.float64)

    adapter_keys = {item[0]: item for item in expected if item[0].startswith("passenger car glider supply by mass,")}
    cases = []
    for car in ARCHETYPES:
        for case in CASES:
            item = adapter_keys[f"passenger car glider supply by mass, {car.label}, {case}"]
            (glider, for_one_kg), = exchange_map(expected[item]).items()
            ref_mass = 1 / for_one_kg
            cases.append((car, case, item, glider, ref_mass))

    checks = np.zeros((matrix.shape[0], len(cases) * 2))
    for index, (_, _, item, glider, ref_mass) in enumerate(cases):
        checks[lca.dicts.product[nodes[glider].id], 2 * index] = 1
        checks[lca.dicts.product[nodes[item].id], 2 * index + 1] = ref_mass
    kernels, audit = calculate_kernels(lca, activities, flows, definitions)
    adjoint, validation = checked_solutions(matrix, kernels, checks, solver_python)

    def ta_inputs(item):
        # Recalculate material amount from board and module links, independently
        # of spreadsheet notes. Legacy background offsets are not a PCB input.
        amounts = exchange_map(expected[item])
        return amounts.get(market("tantalum powder, capacitor-grade"), 0) + fsum(
            amount * ta_inputs(provider) for provider, amount in amounts.items() if provider in expected
        )

    zero_lifetime = one_exchange(background[BASE_GLIDER], USED_GLIDER)
    original = adjoint[lca.dicts.product[background[BASE_GLIDER].id]]
    waste = adjoint[lca.dicts.product[background[USED_GLIDER].id]]
    base_score = original - zero_lifetime * waste
    rows = []
    for car, case, item, glider, ref_mass in cases:
        pcb_mass = car.boards_kg
        values = adjoint[lca.dicts.product[nodes[glider].id]]
        if not np.allclose(values, adjoint[lca.dicts.product[nodes[item].id]] * ref_mass):
            raise ValueError(f"Mass adapter changes impacts for {item}.")
        from_inventory = ta_inputs(glider)
        # Independent evidence-based expectation for the explicit installed Ta.
        checks_ta = {"lower": 0.0004 * pcb_mass}
        if car.basic_equipment:
            checks_ta.update(central=0.000469 * pcb_mass,
                             higher=0.000469 * (pcb_mass - 0.011) + 0.00230738 * 0.011)
        else:
            checks_ta.update(central=0.0012 + 0.000469 * (pcb_mass - 0.982), higher=0.0084175)
        if not isclose(from_inventory, checks_ta[case], abs_tol=1e-12):
            raise ValueError(f"Ta inputs depart from the source case for {glider}.")
        for label, value, baseline in zip(labels, values, base_score * ref_mass, strict=True):
            rows.append((car.label, case, ref_mass, pcb_mass, from_inventory * 1000, label,
                         float(baseline), float(value)))
    with (output / "pilot_relics_scores.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("archetype", "case", "glider_mass_kg", "pcb_mass_kg", "explicit_ta_content_g",
                         "indicator", "legacy_construction_only_kg_per_glider", "pilot_kg_per_glider"))
        writer.writerows(rows)
    validation.update({"methods": labels, "edges_checks": audit, "scored_gliders": len(cases),
                       "method_comparability": "No published comparable RELICS scores. Structural and mass checks only."})
    return validation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--skip-premise", action="store_true", help="Only run the separate Brightway round-trip.")
    parser.add_argument("--solver-python", type=Path, help="Also run RELICS using a Python with scikit-umfpack.")
    args = parser.parse_args()
    output = args.output.resolve()
    pilot_dir = output / "pilot"
    expected = import_workbooks(output)
    if not args.skip_premise:
        report = run_premise(output, pilot_dir, expected)
        print(json.dumps(report, indent=2))
        (output / "premise_dry_run.json").write_text(json.dumps(report, indent=2) + "\n")
    with linked_workbooks(output) as (rebuilt, found, metadata):
        if args.solver_python:
            metadata["relics"] = score_gliders(output, expected, rebuilt, found, args.solver_python)
        print(json.dumps(metadata, indent=2))
    (output / "brightway_roundtrip.json").write_text(json.dumps(metadata, indent=2) + "\n")


if __name__ == "__main__":
    main()
