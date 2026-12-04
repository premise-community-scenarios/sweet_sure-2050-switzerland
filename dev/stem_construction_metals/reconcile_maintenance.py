"""Separate embedded lifecycle purchases into signed Brightway demand vectors."""

from collections import Counter, defaultdict
from functools import lru_cache
import json
from math import fsum, isclose, isfinite
import re

import bw2data as bd
import yaml

from build_conventional_hybrid import archive_records
from build_diesel_hybrid_bus_maxi import BUS_SPECS, MAINTENANCE
from build_diesel_hybrid_lorry import LORRY_SPECS, STARTER_BATTERY, TRACTION_BATTERY
from build_maintenance_register import read
from build_pellet_factory import COMPONENTS
from map_construction import HERE, RUN, WINDOW, dataset_index, resolve_activity, write_csv
from schedule_end_of_life import activity_fields


FIELDS = ("name", "product", "location", "unit", "code")


def agrees(actual, expected):
    return isclose(actual, expected, rel_tol=3e-7, abs_tol=1e-12)


def vector_row(equipment, node, amount, case, age, role, parent, evidence):
    return {"equipment": equipment, "database": node.key[0], **activity_fields(node),
            "demand_per_bundle": amount, "role": role, "case_id": case,
            "service_age_years": age, "source_parent_code": parent, "evidence": evidence}


@lru_cache(maxsize=2048)
def node(database, code):
    return bd.get_node(database=database, code=code)


@lru_cache(maxsize=2048)
def named_edges(key, name):
    matching = tuple((exchange.input.key, exchange["amount"]) for exchange in node(*key).technosphere()
                     if exchange.input["name"] == name and exchange["amount"] > 0)
    if len({provider for provider, _ in matching}) != len(matching) or any(
        provider[0] != key[0] or not isfinite(amount) for provider, amount in matching
    ):
        raise ValueError(f"Unexpected link in {key}: {name}")
    return matching


def paths_from(roots, path):
    """Return nodes with their accumulated purchase scale and their origin path."""
    branches = roots
    for name in path:
        following = []
        for key, scale, _, codes in branches:
            following.extend((supplier, scale * amount, scale, (*codes, supplier[1]))
                             for supplier, amount in named_edges(key, name))
        branches = following
    return branches


def transfer_count(spec, rule, branches):
    lifetime = fsum(amount for _, amount, _, _ in branches)
    if "lifetime_expected" in spec and not agrees(lifetime, spec["lifetime_expected"]):
        raise ValueError(f"Lifetime purchase changed in {rule['id']}: {lifetime}")
    if "per_parent_lifetime_expected" in spec:
        if any(not agrees(amount / parent_scale, spec["per_parent_lifetime_expected"])
               for _, amount, parent_scale, _ in branches):
            raise ValueError(f"Parent lifetime purchase changed in {rule['id']}")
        first_fit = fsum(scale * spec["per_parent_first_fit"] for _, _, scale, _ in branches)
    elif "first_fit" in spec:
        first_fit = spec["first_fit"]
    else:
        first_fit = lifetime * (1 - (spec["share"] if "share" in spec else rule["share"]))
    if not 0 < first_fit < lifetime:
        raise ValueError(f"Invalid first fit for {rule['id']}: {first_fit} of {lifetime}")
    return (lifetime - first_fit) / lifetime


def move_cancellations(equipment, database, case, age, parent_shares, retirement, claimed):
    for i, entry in enumerate(retirement):
        parent = entry["source_parent_code"]
        if parent not in parent_shares:
            continue
        owner, share = parent_shares[parent]
        removed = float(entry["removed_from_construction_per_bundle"])
        if not removed or entry["source_component_code"] != owner:
            continue
        claimed[i] += share
        if claimed[i] > 1 + 1e-12:
            raise ValueError(f"Overlapping treatment transfers in {database}/{equipment}/{entry['code']}")
        if entry["inventory_role"] == "direct_emission":
            raise ValueError(f"Direct biosphere stage transfer requires separate flow accounting: {entry['code']}")
        yield {
            "equipment": equipment, "database": database, **{field: entry[field] for field in FIELDS},
            "demand_per_bundle": -removed * share, "role": "cancel_embedded_retirement", "case_id": case,
            "service_age_years": age, "source_parent_code": parent,
            "evidence": entry["quantity_evidence"] or "Existing end-of-life assignment for this component.",
        }


def split_bundle(database, equipment, base, retirement, rules, modules):
    roots = [((database, row["code"]), float(row["demand_per_bundle"]), 1, (row["code"],))
             for row in base if row["role"] == "construction_component"]
    moves = []
    used_paths, used_retirement = set(), defaultdict(float)
    for module in modules:
        if module["boundary"] != "Present in retained construction root":
            continue
        root, = [branch for branch in roots if branch[0][1] == module["root_code"]]
        if module["input_parent_code"] != root[0][1]:
            raise ValueError(f"New indirect maintenance path needs review: {equipment}")
        branches = paths_from([root], [module["activity"]])
        key, amount, _, codes = next(branch for branch in branches if branch[0][1] == module["code"])
        if codes in used_paths or not agrees(amount, float(module["lifetime_amount_per_bundle"])):
            raise ValueError(f"Maintenance link no longer agrees for {equipment}: {key}")
        used_paths.add(codes)
        moves.append(vector_row(equipment, node(*key), amount, "lifetime_routine_maintenance", "",
                                "maintenance_purchase", codes[-2], "Linked lifetime module. Exact timing unavailable."))
        moves.extend(move_cancellations(equipment, database, "lifetime_routine_maintenance", "",
                                        {key[1]: (codes[0], 1)}, retirement, used_retirement))
    for rule in rules:
        case, age = rule["id"], rule["service_age"]
        for path in rule["paths"]:
            if "equipment" in path and not re.fullmatch(path["equipment"], equipment):
                continue
            branches = paths_from(roots, path["path"])
            share = transfer_count(path, rule, branches)
            parent_shares = {}
            for key, quantity, _, codes in branches:
                if codes in used_paths:
                    raise ValueError(f"Duplicate split in {database}/{equipment}: {codes}")
                used_paths.add(codes)
                moves.append(vector_row(equipment, node(*key), quantity * share, case, age, "replacement_purchase",
                                        codes[-2], rule["evidence"]))
                if rule.get("retirement_within_component"):
                    parent_shares[key[1]] = (codes[0], share)
                if continuation := rule.get("retirement_parent_path"):
                    end = paths_from([(key, quantity, 1, codes)], continuation)
                    if not end:
                        raise ValueError(f"Missing retirement component for {case}")
                    parent_shares.update({child[1]: (trace[0], share) for child, _, _, trace in end})
            reversals = list(move_cancellations(equipment, database, case, age, parent_shares,
                                               retirement, used_retirement))
            if rule.get("expected_cancellations") and not reversals:
                raise ValueError(f"Missing known embedded retirement offsets for {case}")
            moves.extend(reversals)
    construction = [
        {**row, "demand_per_bundle": float(row["demand_per_bundle"]), "case_id": "",
         "service_age_years": "", "source_parent_code": "", "evidence": ""}
        for row in base
    ]
    construction.extend({**row, "demand_per_bundle": -row["demand_per_bundle"],
                         "role": "transfer_to_service"} for row in moves)
    return construction, moves


def live_activity(database, index, selector, unit):
    match = resolve_activity(index, selector)
    if match is None or match[1] != unit:
        raise ValueError(f"Missing exact reference {selector} ({unit}) in {database}")
    return node(database, match[-1])


def hybrid_purchases(approved):
    """Restore quantities deliberately excluded by the existing hybrid workbooks."""
    bus_ids = {record[0]: record[1] for record in BUS_SPECS.values()}
    lorry_ids = {f"diesel_hybrid_lorry_{size}": record[0] for size, record in LORRY_SPECS.items()}
    _, archive = archive_records(*sorted(set(bus_ids.values()) | set(lorry_ids.values())))
    for equipment, version in (bus_ids | lorry_ids).items():
        source = archive[version]
        for row in source["inventory_snapshot"]["exchanges"]:
            if row["type"] != "technosphere" or row["amount"] <= 0:
                continue
            name = row["name"]
            selector = (name, row["location"], row["reference product"])
            evidence = f"CLIC archive record {version}. The approved first-build inventory already removed this share."
            if name == MAINTENANCE or name.startswith("maintenance, lorry "):
                yield equipment, selector, row["unit"], row["amount"], 0, "excluded_vehicle_maintenance", evidence
            elif equipment in lorry_ids and name in (STARTER_BATTERY, TRACTION_BATTERY):
                first = approved[equipment, selector]
                if first <= 0 or (first > row["amount"] and not agrees(first, row["amount"])):
                    raise ValueError(f"Unexpected hybrid first-fit quantity: {equipment}/{selector}")
                if not agrees(first, row["amount"]):
                    yield equipment, selector, row["unit"], row["amount"], first, "excluded_vehicle_battery", evidence


def pellet_purchases():
    """Recover excluded parts and materials from the same recipe as the first fit."""
    ledger = read(RUN / "pellet_factory/source_ledger.tsv", "\t")
    stages = {stage: next(float(row["amount"]) for row in ledger
                         if row["stage"] == "Factory" and row["product"] == ""
                         and f"of the {stage.lower()} through" in row["decision"])
              for stage, *_ in COMPONENTS.values()}
    for row in ledger:
        if not row["supplier"] or not row["factor"]:
            continue
        stage = row["stage"]
        factor = float(row["factor"])
        amount = float(row["amount"])
        if stage == "Machinery and fixed works":
            lifetime = amount
            case = "excluded_pellet_machinery"
        elif stage == "Storage silos":
            lifetime = amount * stages[stage] * 2
            case = "excluded_pellet_silo"
        elif stage in ("Drying hall", "Pelletizing building") and row["decision"].startswith("Retain the first-installation"):
            if row["unit"] in ("megajoule", "kilowatt hour"):
                continue
            lifetime = amount * stages[stage]
            case = "excluded_pellet_building_parts"
        else:
            continue
        first = amount * factor
        if lifetime > first and not agrees(lifetime, first):
            yield ("pellets_factory", (row["supplier"], row["location"], row["product"]), row["target_unit"],
                   lifetime, first, case, row["decision"])


def ptl_diesel_purchases():
    quantities_per_pair = {"RWGS catalyst": 2 * 440, "market for zeolite, powder": 2 * 1780}
    for row in read(RUN / "ptl_diesel/source_ledger.tsv", "\t"):
        supplier = row["supplier"]
        if row["stage"] != "RWGS construction" or supplier not in quantities_per_pair:
            continue
        original = float(row["amount"])
        first = original * float(row["factor"])
        lifetime = first * original / quantities_per_pair[supplier]
        yield ("ptl_diesel", (supplier, row["location"], row["product"]), row["target_unit"],
               lifetime, first, "excluded_ptl_reference_media",
               "Historical RWGS recipe buys 7.5 charge equivalents. Keep this reference separate from the approved four-year renewal interval over 20 years.")


def operation_split(database, index, spec, first_fit):
    operation_selector = tuple(spec["operation"])
    operation = live_activity(database, index, operation_selector, spec["output_unit"])
    equipment = spec["equipment"]
    lifetime_output = spec.get("source_output_per_bundle")
    for component, name, location, product, *expected in spec["providers"]:
        provider = live_activity(database, index, (name, location, product), "unit")
        (key, amount), = named_edges(operation.key, name)
        if key != provider.key:
            raise ValueError(f"Operating infrastructure link changed for {operation.key}")
        equivalent = amount * lifetime_output if lifetime_output else None
        if expected and not agrees(equivalent, expected[0]):
            raise ValueError(f"Operating source coefficient changed for {operation.key}/{name}")
        if component == "stack" and not agrees(first_fit[provider.key[1]], 1):
            raise ValueError(f"Expected one fitted stack for {database}/{equipment}")
        yield {
            "equipment": equipment, "database": database, "operation_name": operation["name"],
            "operation_product": operation["reference product"], "operation_location": operation["location"],
            "operation_unit": operation["unit"], "operation_code": operation.key[1],
            **activity_fields(provider), "linked_component": component,
            "existing_infrastructure_per_output": amount, "amount_to_add_as_signed_demand_per_output": -amount,
            "reference_lifetime_output_per_bundle": lifetime_output or "",
            "reference_units_per_bundle": equivalent if equivalent is not None else "",
            "application": "Apply only to operational output already represented in separate cohort infrastructure inventories.",
        }


def sums(rows):
    by_code = defaultdict(list)
    for row in rows:
        by_code[row["code"]].append(float(row["demand_per_bundle"]))
    return {code: fsum(amounts) for code, amounts in by_code.items()}


def main():
    spec = yaml.safe_load((HERE / "maintenance_reconciliation.yaml").read_text())
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]]
    anchor = next(db for db in databases if f"-SPS1_bas0-{WINDOW[0]}-" in db)
    output = RUN / "maintenance" / "reconciled"
    retirement = RUN / "end_of_life"
    bundles = defaultdict(list)
    for row in read(retirement / "retirement_cohorts.csv"):
        bundles[row["equipment"], row["design_database"]].append(row)
    equipment = {asset for asset, _ in bundles}
    base, treatment, modules, customs = (defaultdict(list) for _ in range(4))
    for path, index in (
        (retirement / "construction_demands.csv", base),
        (retirement / "retirement_recipes.csv", treatment),
        (RUN / "maintenance/linked_lifetime_modules.csv", modules),
        (RUN / "construction_mapping/initial_build_demands.csv", customs),
    ):
        for row in read(path):
            if row["equipment"] in equipment:
                index[row["equipment"], row["database"]].append(row)
    if set(base) != {(asset, db) for asset in equipment for db in databases}:
        raise ValueError("Approved construction is missing a projected design edition")
    rules = {asset: [rule for rule in spec["construction"] if re.fullmatch(rule["equipment"], asset)]
             for asset in equipment}
    if {rule["id"] for cases in rules.values() for rule in cases} != {rule["id"] for rule in spec["construction"]}:
        raise ValueError("Unused reconciliation rule")
    approved = {(asset, (row["input_activity"], row["input_location"], row["input_product"])):
                float(row["initial_amount_per_bundle"]) for (asset, db), rows in customs.items()
                if db == anchor for row in rows}
    historical = [*hybrid_purchases(approved), *pellet_purchases(), *ptl_diesel_purchases()]
    operations = spec["operation"]
    names = {selector[0] for _, selector, _, *_ in historical}
    names.update(entry["operation"][0] for entry in operations)
    names.update(provider[1] for entry in operations for provider in entry["providers"])
    construction, moves, reference, op_rows, op_service, cover = [], [], [], [], [], []
    for database in databases:
        index = dataset_index(database, names)
        new_by_asset = defaultdict(set)
        reference_by_asset = defaultdict(set)
        for asset, selector, unit, lifetime, first, case, evidence in historical:
            provider = live_activity(database, index, selector, unit)
            row = vector_row(asset, provider, lifetime - first, case, "", "previously_excluded_purchase",
                             "", evidence)
            reference.append({**row, "original_lifetime_amount": lifetime, "first_fit_amount": first,
                              "reference_scope": "Already excluded from approved construction. Source-equivalent quantities."})
            reference_by_asset[asset].add(case)
        for asset in sorted(equipment):
            key = (asset, database)
            for row in customs[key]:
                lifetime, first = map(float, (row["original_amount_per_bundle"], row["initial_amount_per_bundle"]))
                if first < lifetime:
                    provider = node(database, row["input_code"])
                    reference.append({
                        **vector_row(asset, provider, lifetime - first, "existing_first_fit_deduction", "",
                                     "previously_excluded_purchase", "", row["reference_activity"]),
                        "original_lifetime_amount": lifetime, "first_fit_amount": first,
                        "reference_scope": "Recorded in operating infrastructure. Cross-reference only, see operation exclusions.",
                    })
                    reference_by_asset[asset].add("existing_first_fit_deduction")
            built, moved = split_bundle(database, asset, base[key], treatment[key], rules[asset], modules[key])
            construction.extend(built)
            moves.extend(moved)
            new_by_asset[asset].update(row["case_id"] for row in moved)
            original, recombined = sums(base[key]), sums([*built, *moved])
            if any(not agrees(original.get(code, 0), recombined.get(code, 0)) for code in original.keys() | recombined.keys()):
                raise ValueError(f"Demand reconciliation failed for {key}")
            coverage = {
                "equipment": asset, "database": database,
                "construction_rows": len(built), "moved_service_rows": len(moved),
                "transferred_cases": "; ".join(sorted(new_by_asset[asset])),
                "prior_separation_evidence": "; ".join(sorted(reference_by_asset[asset])),
            }
            cover.append(coverage)
        for entry in operations:
            asset = entry["equipment"]
            fit = sums(base[asset, database])
            rows = list(operation_split(database, index, entry, fit))
            op_rows.extend(rows)
            for row in rows:
                if row["linked_component"] == "stack":
                    ages, = {part["replacement_lifetime_years"] for part in treatment[asset, database]
                             if part["source"] == "operating_inventory_treatment" and part["replacement_lifetime_years"]
                             and part["product"].startswith("used electrolyzer stack")}
                    provider = node(database, row["code"])
                    amount = row["reference_units_per_bundle"] - fit[provider.key[1]]
                    if not agrees(amount, len(ages.split(","))):
                        raise ValueError(f"Source stack count disagrees with replacement ages for {database}/{asset}")
                    op_service.append(vector_row(asset, provider, amount, "operation_bundled_stack", ages,
                                                 "replacement_purchase", row["operation_code"],
                                                 "Lifetime stacks in the source operation minus the one first-fit stack."))
                elif row["linked_component"] == "balance":
                    ages, = {part["replacement_lifetime_years"] for part in treatment[asset, database]
                             if part["source"] == "operating_inventory_treatment" and part["replacement_lifetime_years"]
                             and part["product"].startswith("used motor drive assembly")}
                    for item in customs[asset, database]:
                        lifetime, first = map(float, (item["original_amount_per_bundle"], item["initial_amount_per_bundle"]))
                        if lifetime <= first:
                            continue
                        provider = node(database, item["input_code"])
                        linked, = named_edges((database, row["code"]), provider["name"])
                        if linked[0] != provider.key or not agrees(linked[1], lifetime):
                            raise ValueError(f"Operation balance-of-plant drive link differs for {database}/{asset}")
                        op_service.append(vector_row(asset, provider, lifetime - first, "operation_bundled_drives", ages,
                                                     "replacement_purchase", row["code"],
                                                     "Lifetime drives in the operation's balance of plant minus the first-fit drives."))
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("first_build_demands", construction), ("transferred_service_demands", moves),
                       ("already_excluded_service_purchases", reference), ("operating_infrastructure_exclusions", op_rows),
                       ("operating_replacement_demands", op_service),
                       ("coverage", cover)):
        write_csv(output / f"{name}.csv", rows)
    summary = {
        "brightway_project": catalogue["project"], "editions": len(databases), "designs": len(equipment),
        "reconciled_design_editions": len(cover), "designs_with_current_construction_transfers": len({r["equipment"] for r in moves}),
        "designs_with_previously_excluded_purchases": len({r["equipment"] for r in reference}),
        "routine_maintenance_designs_transferred": len({r["equipment"] for r in moves if r["role"] == "maintenance_purchase"}),
        "transferred_lines_by_role": dict(Counter(row["role"] for row in moves)),
        "pre_existing_construction_biosphere_adjustments": "../../end_of_life/construction_biosphere_adjustments.csv",
        "operation_designs_reconciled": sorted({row["equipment"] for row in op_rows}),
        "reconciliation": "First build plus transferred service equals the approved signed per-bundle demand at every provider.",
    }
    (output / "validation.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
