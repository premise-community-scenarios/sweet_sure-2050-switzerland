"""Resolve the STEM construction crosswalk to Brightway activities."""

from collections import defaultdict
import csv
from fnmatch import fnmatchcase
import json
import math
from pathlib import Path
import re

import bw2data as bd
from bw2data.backends import ActivityDataset
import yaml


HERE = Path(__file__).resolve().parent
RUN = HERE.parents[1] / "results/stem_construction_metals"
STEM = HERE / "inputs/stem_sps_baselines.csv"
YAML = HERE / "construction_mapping.yaml"
WINDOW = (2025, 2050)

GROUPS = {
    "Electricity generation capacity additions": "electricity",
    "Space and water heat boiler capacity additions in Residential sector": "residential",
    "Process and space heating capacity additions in industry sectors": "industry",
    "Space water and process heat boiler capacity additions in Services sectors": "services",
    "Domestic hydrogen production capacity additions": "hydrogen",
    "Other fuel synthesis capacity additions": "fuel",
    "Cars stock additions": "cars",
    "Urban buses stock additions": "urban buses",
    "Coaches stock additions": "coaches",
    "Light duty vehicles stock additions": "light duty vehicles",
    "Heavy duty vehicles stock additions": "heavy duty vehicles",
}
BASIS = {
    "GWe/yr.": {"MWe", "MWp"}, "GWth/yr.": {"MWth"},
    "GW-H2/yr.": {"MWH2"}, "GW-output/yr.": {"MWfuel"},
    "Million": {"vehicle"}, "Thousand": {"vehicle"},
}
CAR_BANDS = ("<60", "60-100", "100-140", ">140")
LIFECYCLE = re.compile(r"\b(?:treatment of used|market for used|dismantling|attributed treatment|end[- ]of[- ]life|disposal of|market for waste)\b", re.I)


def read_stem():
    inputs = defaultdict(list)
    with STEM.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            name = row["variables"].strip()
            family = name.partition("|")[0]
            if family in GROUPS or family == "Cars stock additions additions":
                inputs[name].append(row)
    # The unqualified car total has an extra word in the original workbook.
    return {name: rows for name, rows in inputs.items() if "|" in name
            and not any(other.startswith(name + "|") for other in inputs)}


def resolve_rule(rules, name):
    matches = [rule for pattern, rule in rules.items() if fnmatchcase(name, pattern)]
    if len(matches) != 1:
        raise ValueError(f"Expected one rule for {name!r}, got {matches}")
    return matches[0]


def select_equipment(spec, group, suffix):
    if group in spec["vehicles"]:
        leaf = suffix.rsplit("|", 1)[-1]
        if 'existing' in leaf.lower():
            return "existing_stock", {"status": "existing_stock", "note": "Existing-vehicle row. No new manufacturing asset assigned."}
        vehicle = resolve_rule(spec["vehicles"][group], leaf)
        if "equipment" in vehicle:
            identifier = vehicle["equipment"]
            equipment = spec["equipment"][identifier]
            return identifier, {**equipment, "note": vehicle.get("note", equipment["note"])}
        if not vehicle.get("activity"):
            return "unresolved_vehicle", vehicle
        name = vehicle["activity"]
        if "sizes" in vehicle:
            band = leaf.rsplit("(", 1)[-1].replace(" ", "").removesuffix("kW)")
            name = name.format(size=vehicle["sizes"][CAR_BANDS.index(band)])
        comment = vehicle.get("note", "One representative vehicle from the prospective Premise manufacturing inventories. Vehicle dimensions and duty mix are illustrative.")
        return name, {
            "status": vehicle["status"], "rating": 1, "basis": "vehicle",
            "activities": [[name, vehicle.get("location", "RER")]],
            "note": comment + " Separate production and first equipment fit from replacement and end-of-life before scoring.",
        }
    family = spec["heat"][group] if group in spec["heat"] else spec[group]
    identifier = resolve_rule(family, suffix)
    return identifier, spec["equipment"][identifier]


def dataset_index(database, names):
    model = ActivityDataset
    index = defaultdict(list)
    for name, product, location, code, data in model.select(
        model.name, model.product, model.location, model.code, model.data
    ).where(model.database == database, model.name.in_(names)).tuples().iterator():
        index[name, location].append((product, data.get("unit"), code))
    return index


def resolve_activity(index, selector):
    name, location, *product = selector
    hits = [match for match in index[name, location] if not product or match[0] == product[0]]
    return hits[0] if len(hits) == 1 else None


def read_initial_build_workbook(path):
    from bw2io import ExcelImporter

    dataset, = ExcelImporter(str(path)).data
    production = [exc for exc in dataset["exchanges"] if exc["type"] == "production"]
    if len(production) != 1 or production[0]["amount"] != 1 or dataset["unit"] != "unit":
        raise ValueError(f"Expected one package of reference production in {path}")
    fields = ("name", "reference product", "unit", "location")
    if any(production[0].get(field) != dataset[field] for field in fields):
        raise ValueError(f"Reference production does not match the activity in {path}")
    inputs = {}
    for exc in dataset["exchanges"]:
        if exc["type"] == "production":
            continue
        if exc["type"] != "technosphere":
            raise ValueError(f"Expected only supplier exchanges in {path}: {exc}")
        selector = (exc["name"], exc["location"], exc["reference product"])
        amount = float(exc["amount"])
        if not math.isfinite(amount) or amount == 0 or selector in inputs:
            raise ValueError(f"Invalid or duplicate initial-build exchange in {path}: {exc}")
        inputs[selector] = (exc["unit"], amount)
    if not inputs:
        raise ValueError(f"No supplier exchanges in {path}")
    return dataset["name"], dataset["location"], inputs


def read_scenario_suppliers(path):
    """Load supplier demands traced through the source components in each scenario."""
    from contextlib import closing
    from openpyxl import load_workbook

    demands = defaultdict(dict)
    with closing(load_workbook(path, read_only=True, data_only=True)) as workbook:
        rows = workbook["Scenario suppliers"].iter_rows(min_row=3, values_only=True)
        for database, name, location, product, unit, amount in rows:
            selector = (name, location, product)
            if not all((database, name, location, product, unit)) or not math.isfinite(amount) or amount == 0:
                raise ValueError(f"Invalid scenario supplier {selector} in {path}")
            if selector in demands[database]:
                raise ValueError(f"Duplicate scenario supplier {selector} in {database}")
            demands[database][selector] = (unit, amount)
    return demands


def exact_workbook_providers(database, index, demands):
    for selector, (unit, amount) in demands.items():
        match = resolve_activity(index, selector)
        if match is None or match[1] != unit:
            raise ValueError(f"Missing exact workbook provider {selector}, {unit}, in {database}")
        yield selector, unit, amount, match[2]


def linked_workbook_providers(database, source, demands):
    """Resolve the retained workbook inputs through the scenario's source activity."""
    node = bd.get_node(database=database, code=source[2])
    exchanges = defaultdict(list)
    for exchange in node.technosphere():
        provider = exchange.input
        key = (provider["name"], provider["reference product"], provider["unit"])
        exchanges[key].append(exchange)
    for (name, _, product), (unit, amount) in demands.items():
        matches = exchanges[name, product, unit]
        if len(matches) != 1:
            raise ValueError(f"Expected one source input {(name, product, unit)} in {node.key}")
        exchange, = matches
        provider = exchange.input
        # The workbook can round the final digits of a source amount.
        if provider.key[0] != database or not math.isclose(exchange["amount"], amount, rel_tol=1e-12):
            raise ValueError(f"Expected one unchanged source input {(name, product, unit)} in {node.key}")
        yield (name, provider["location"], product), unit, amount, provider.key[1]


def lifecycle_links(database, code):
    node = bd.get_node(database=database, code=code)
    return sorted({exc.input["name"] for exc in node.technosphere() if LIFECYCLE.search(exc.input["name"])})


def initial_build_demands(database, equipment, selector, code, unit, quantity, replacements):
    """Expand components that include explicitly identified spare units."""
    node = bd.get_node(database=database, code=code)
    if lifecycle_links(database, code):
        raise ValueError(f"Unexpected direct lifecycle links in {node.key}")
    production = list(node.production())
    if len(production) != 1 or production[0].input.key != node.key or production[0]["amount"] != 1:
        raise ValueError(f"Expected one unit of reference production for {node.key}")
    if replacements is None:
        suppliers = [(node, quantity, quantity)]
    else:
        if any(node.biosphere()):
            raise ValueError(f"Cannot replace {node.key} with inputs alone: it has direct biosphere flows")
        suppliers = []
        applied = set()
        for exc in node.technosphere():
            supplier = exc.input
            amount = exc["amount"]
            initial = amount
            if supplier["name"] in replacements:
                original, initial = replacements[supplier["name"]]
                if amount != original or supplier["name"] in applied:
                    raise ValueError(f"Unexpected replacement quantity or duplicate input in {node.key}: {supplier.key}")
                applied.add(supplier["name"])
            if amount < 0 or initial < 0 or supplier.key[0] != database:
                raise ValueError(f"Unexpected input in initial build expansion for {node.key}: {supplier.key}")
            suppliers.append((supplier, amount * quantity, initial * quantity))
        if applied != replacements.keys():
            raise ValueError(f"Missing expected replacement input in {node.key}")
    return [{"equipment": equipment, "database": database, "reference_activity": selector[0],
             "reference_unit": unit, "input_activity": supplier["name"], "input_product": supplier["reference product"],
             "input_location": supplier["location"], "input_code": supplier.key[1], "input_unit": supplier["unit"],
             "original_amount_per_bundle": original, "initial_amount_per_bundle": initial}
            for supplier, original, initial in suppliers]


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [r for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]]
    anchor = next(r["database"] for r in databases if r["scenario"] == "SPS1_bas0" and r["year"] == WINDOW[0])
    config = yaml.safe_load(YAML.read_text())
    stem = read_stem()
    selected = {}
    for variable in stem:
        family, _, path = variable.partition("|")
        selected[variable] = select_equipment(config, GROUPS[family], path)
    workbook_paths = {identifier: equipment["initial_build_workbook"] for identifier, equipment in selected.values()
                      if "initial_build_workbook" in equipment}
    workbooks = {identifier: read_initial_build_workbook(RUN / path) for identifier, path in workbook_paths.items()}
    scenario_suppliers = {
        identifier: read_scenario_suppliers(RUN / workbook_paths[identifier])
        for identifier, equipment in selected.values() if equipment.get("initial_build_scenario_suppliers")
    }
    for identifier, demands_by_database in scenario_suppliers.items():
        if set(demands_by_database) != {r["database"] for r in databases}:
            raise ValueError(f"Scenario supplier coverage does not match the reporting databases for {identifier}")
        workbook_demands = workbooks[identifier][2]
        anchor_demands = demands_by_database[anchor]
        if anchor_demands != workbook_demands:
            raise ValueError(f"Scenario supplier demands do not match the anchor workbook for {identifier}")
    workbook_sources = {identifier: tuple(equipment["initial_build_source_activity"])
                        for identifier, equipment in selected.values() if "initial_build_source_activity" in equipment}
    selectors = {tuple(selector) for _, equipment in selected.values() for selector in equipment.get("activities", [])}
    selectors.update(workbook_sources.values())
    for identifier, (_, _, demands) in workbooks.items():
        if identifier not in workbook_sources:
            selectors.update(demands)
    for demands_by_database in scenario_suppliers.values():
        for demands in demands_by_database.values():
            selectors.update(demands)
    selectors = sorted(selectors)
    names = sorted({selector[0] for selector in selectors})
    indexes = {r["database"]: dataset_index(r["database"], names) for r in databases}
    component_info = {}
    coverage = []
    for selector in selectors:
        found = resolve_activity(indexes[anchor], selector)
        linked = lifecycle_links(anchor, found[2]) if found else []
        canon = found[:2] if found else None
        component_info[selector] = (found, linked)
        for r in databases:
            hit = resolve_activity(indexes[r["database"]], selector)
            coverage.append({"activity": selector[0], "location": selector[1], "expected_product": selector[2] if len(selector) == 3 else (canon[0] if canon else ""),
                             "scenario": r["scenario"], "year": r["year"], "database": r["database"],
                             "code": hit[2] if hit and hit[:2] == canon else "", "resolved": bool(hit and hit[:2] == canon)})

    mapped = []
    components = {}
    initial_build = []
    expanded_equipment = set()
    for variable, rows in stem.items():
        identifier, eq = selected[variable]
        annual_unit = rows[0]["unit"]
        rates = [float(row[str(year)]) for row in rows for year in range(WINDOW[0], WINDOW[1] + 1) if str(year) in row and row[str(year)]]
        activity_status, location_status = [], []
        activity_labels = []
        component_quantities = eq.get("component_quantities", {})
        initial_inputs = eq.get("initial_build_inputs", {})
        workbook = workbooks.get(identifier)
        if workbook:
            name, location, demands = workbook
            activity_labels.append(f"{name} ({location})")
            if identifier not in expanded_equipment:
                source_selector = workbook_sources.get(identifier)
                for record in databases:
                    database = record["database"]
                    if source_selector:
                        source = resolve_activity(indexes[database], source_selector)
                        if source is None or source[1] != "unit":
                            raise ValueError(f"Missing workbook source activity {source_selector} in {database}")
                        providers = linked_workbook_providers(database, source, demands)
                    else:
                        database_demands = scenario_suppliers[identifier][database] if identifier in scenario_suppliers else demands
                        providers = exact_workbook_providers(database, indexes[database], database_demands)
                    for selector, unit, amount, code in providers:
                        initial_build.append({
                            "equipment": identifier, "database": database, "reference_activity": name,
                            "reference_unit": "unit", "input_activity": selector[0], "input_product": selector[2],
                            "input_location": selector[1], "input_code": code, "input_unit": unit,
                            "original_amount_per_bundle": amount, "initial_amount_per_bundle": amount,
                        })
                expanded_equipment.add(identifier)
        component_names = {selector[0] for selector in eq.get("activities", [])}
        if (component_quantities.keys() | initial_inputs.keys()) - component_names:
            raise ValueError(f"Unknown component rule for {identifier}")
        for selector in map(tuple, eq.get("activities", [])):
            quantity = component_quantities.get(selector[0], 1)
            if not math.isfinite(quantity) or quantity <= 0:
                raise ValueError(f"Invalid component quantity for {identifier}: {selector[0]}")
            found, linked = component_info[selector]
            canon = found[:2] if found else None
            matches = [resolve_activity(indexes[r["database"]], selector) for r in databases]
            availability = sum(hit is not None and hit[:2] == canon for hit in matches)
            activity_status.append(bool(linked))
            location_status.append(availability == len(databases))
            activity_labels.append(f"{selector[0]} ({selector[1]})")
            components[identifier, selector] = {
                "equipment": identifier, "dataset": selector[0], "location": selector[1],
                "reference_product": found[0] if found else "", "lca_unit": found[1] if found else "",
                "quantity_per_bundle": quantity, "reference_scenario": anchor,
                "reference_code": found[2] if found else "", "resolved_database_count": availability,
                "required_database_count": len(databases), "direct_lifecycle_links": "; ".join(linked),
            }
            if initial_inputs and identifier not in expanded_equipment:
                if availability != len(databases):
                    raise ValueError(f"Cannot build the initial demand for {identifier}: missing activity {selector}")
                for record, hit in zip(databases, matches, strict=True):
                    initial_build.extend(initial_build_demands(
                        record["database"], identifier, selector, hit[2], hit[1], quantity,
                        initial_inputs.get(selector[0]),
                    ))
        if initial_inputs:
            expanded_equipment.add(identifier)
        basis = eq.get("basis")
        rating = eq.get("rating")
        status = eq["status"]
        if location_status and not all(location_status):
            status = "dataset_gap"
        approved_partial = status == "partial" and eq.get("partial_conversion_approved", False)
        comparable = basis in BASIS[annual_unit] and rating and (status in {"matched", "proxy"} or approved_partial)
        workbook_factor = 1_000_000 if annual_unit == "Million" else 1000
        annual_factor = 1 if basis == "vehicle" else 1000
        mapped.append({
            "group": GROUPS[variable.partition("|")[0]], "stem_variable": variable,
            "stem_unit": annual_unit, "has_positive_additions": any(value > 0 for value in rates),
            "max_reported_period_additions": max(rates, default=0), "equipment": identifier,
            "mapping_status": status, "lca_activities": "; ".join(activity_labels),
            "partial_conversion_approved": approved_partial,
            "initial_build_recipe": "initial_build_demands.csv" if initial_inputs or workbook else "",
            "reference_capacity_per_bundle": rating,
            "capacity_basis": basis, "bundles_per_workbook_unit": workbook_factor / rating if comparable else "",
            "bundles_per_dashboard_unit": annual_factor / rating if comparable else "",
            "requires_construction_scope_review": bool(workbook) or any(activity_status) or basis == "vehicle" or status in {"partial", "needs_basis", "unresolved", "dataset_gap"},
            "basis_and_limitations": eq["note"],
        })

    out = RUN / "construction_mapping"
    out.mkdir(exist_ok=True)
    write_csv(out / "stem_construction_crosswalk.csv", mapped)
    write_csv(out / "construction_components.csv", list(components.values()))
    write_csv(out / "activity_coverage.csv", coverage)
    if initial_build:
        write_csv(out / "initial_build_demands.csv", initial_build)
    print(f"Mapped {len(mapped)} detailed STEM rows and checked {len(selectors)} activity identities across {len(databases)} databases.")
    print("Unresolved exact identifiers:", [(selector, found) for selector, (found, _) in component_info.items() if found is None])


if __name__ == "__main__":
    main()
