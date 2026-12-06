"""Register service needs and their procurement and spent-part inventories."""

import csv
import json
from collections import Counter, defaultdict
from math import fsum, isfinite
import re

import bw2data as bd
import yaml
from bw2data.backends import ActivityDataset

from audit_recycling_credits import exchanges
from map_construction import HERE, RUN, WINDOW, dataset_index, resolve_activity, write_csv


ANCHOR_SCENARIO = "SPS1_bas0"
SERVICE_MODULE = re.compile(r"\b(maintenance|overhaul|repair|refurbishment)\b", re.I)
FOREGROUND = re.compile(
    r"market |plant|turbine|pump|boiler|inverter|converter|furnace|solar collector|"
    r"equipment|engine|fuel cell|electrolyzer|electrolyser|powertrain|vehicle|"
    r"battery|gasifier|silo|flue gas|lorry|generator|stack", re.I,
)
BACKGROUND = re.compile(
    r"electricity|tap water|factory construction|freight|market for (heat|steel|cement|"
    r"natural gas|diesel|copper|aluminium)|transport,|fuel oil", re.I,
)


def read(path, delimiter=","):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def linked_modules(database, roots, retained):
    """Search the reference build and up to two named foreground intermediaries."""
    paths = defaultdict(list)
    for root in roots:
        paths[root["code"]].append((root["equipment"], float(root["quantity"]), (root["code"],)))
    activities = {}
    for depth in range(3):
        inputs = [
            (code, supplier, float(row["amount"]))
            for code, source_database, supplier, _, row in exchanges(database, paths, ("technosphere",))
            if source_database == database and row["amount"] > 0
        ]
        needed = {supplier for _, supplier, _ in inputs} | paths.keys()
        missing = sorted(needed - activities.keys())
        for part in range(0, len(missing), 500):
            codes = missing[part:part + 500]
            model = ActivityDataset
            rows = model.select(model.code, model.name, model.product, model.location, model.data).where(
                model.database == database, model.code.in_(codes),
            ).tuples().iterator()
            activities.update({code: (name, product, location, data["unit"]) for code, name, product, location, data in rows})
        next_paths = defaultdict(list)
        for parent, supplier, amount in inputs:
            name, product, location, unit = activities[supplier]
            for equipment, quantity, path in paths[parent]:
                if SERVICE_MODULE.search(name):
                    if (equipment, path[0]) in retained:
                        boundary = "Present in retained construction root"
                    else:
                        boundary = "Original design link. Check presence in approved first-fit or operation."
                    yield {
                        "equipment": equipment, "database": database, "root_activity": activities[path[0]][0],
                        "root_code": path[0], "input_parent": activities[parent][0], "input_parent_code": parent,
                        "activity": name, "reference_product": product, "location": location, "unit": unit,
                        "code": supplier, "lifetime_amount_per_bundle": amount * quantity,
                        "frequency": "Lifetime service bundle. Event intervals unavailable.", "boundary": boundary,
                    }
                elif depth < 2 and supplier not in path and FOREGROUND.search(name) and not BACKGROUND.search(name):
                    next_paths[supplier].append((equipment, quantity * amount, (*path, supplier)))
        paths = next_paths
        if not paths:
            break


def source_ledger(case):
    if "ledger" not in case:
        return []
    source, stage, label = case["ledger"]
    rows = [
        row for row in read(RUN / source, "\t")
        if re.search(stage, row["stage"]) and re.search(label, row["label"])
    ]
    if not rows:
        raise ValueError(f"No ledger rows for {case['id']}")
    return rows


def case_pairs(spec, equipment):
    ids = [case["id"] for case in spec]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate maintenance case id")
    for case in spec:
        match = [asset for asset in sorted(equipment) if re.fullmatch(case["equipment"], asset)]
        if not match:
            raise ValueError(f"No projected equipment for {case['id']}")
        if "by_equipment" in case and set(match) != case["by_equipment"].keys():
            raise ValueError(f"Provider overrides missing for {case['id']}")
        ledger = source_ledger(case)
        for asset in match:
            providers = case.get("by_equipment", {}).get(asset, case).get("providers", [])
            yield case, asset, providers, ledger


def linked_amount(database, roots, direct, equipment, path, provider_code=None):
    """Read quantity from a declared original-component path, or the custom first-fit vector."""
    pending = []
    if equipment in direct and path[0] in direct[equipment]:
        pending.extend(direct[equipment][path[0]])
        path = path[1:]
    else:
        pending.extend((row["code"], float(row["quantity"])) for row in roots[equipment])
    for name in path:
        next_inputs = []
        for parent, factor in pending:
            node = bd.get_node(database=database, code=parent)
            next_inputs.extend(
                (exchange.input.key[1], factor * exchange["amount"])
                for exchange in node.technosphere()
                if exchange.input["name"] == name and exchange["amount"] > 0
            )
        pending = next_inputs
    if not pending or (provider_code and any(code != provider_code for code, _ in pending)):
        raise ValueError(f"Unresolved quantity origin for {database} / {equipment}: {path} / {provider_code}")
    return fsum(amount for _, amount in pending)


def provider_rows(database, pairs, first_fit, roots, direct):
    names = {item[0] for _, _, providers, _ in pairs for item in providers}
    names.update(row["supplier"] for _, _, _, ledger in pairs for row in ledger if row.get("supplier"))
    index = dataset_index(database, names)
    for case, equipment, providers, ledger in pairs:
        for name, location, product, *amount in providers:
            exact = resolve_activity(index, (name, location, product))
            if not exact:
                raise ValueError(f"Unresolved provider for {case['id']}: {database}, {name}, {location}, {product}")
            _, unit, code = exact
            quantity_basis = ""
            original_amount = ""
            if case.get("use_first_fit_amount"):
                amount = [first_fit[equipment, code]]
                quantity_basis = "Approved first-fit quantity"
            if "quantity_from" in case:
                source_path = case["quantity_from"]["path"]
                path = [name if part == "@provider" else part for part in source_path]
                quantity_basis = " > ".join(path)
                quantity = linked_amount(
                    database, roots, direct, equipment, path, code if source_path[-1] == "@provider" else None,
                )
                if "event_factor" in case["quantity_from"]:
                    amount = [quantity * case["quantity_from"]["event_factor"]]
                else:
                    original_amount = quantity
            elif amount and not quantity_basis:
                quantity_basis = "Source or engineering value documented in the case"
            if amount and (not isfinite(amount[0]) or amount[0] <= 0):
                raise ValueError(f"Invalid event amount for {case['id']}")
            yield {
                "case_id": case["id"], "equipment": equipment, "database": database, "activity": name,
                "reference_product": product, "location": location, "unit": unit, "code": code,
                "amount_per_event_per_bundle": amount[0] if amount else "",
                "original_quantity_per_bundle": original_amount, "quantity_basis": quantity_basis,
                "ledger_stage": "", "ledger_label": "", "evidence": "",
            }
        for row in ledger:
            name, location, product = (row.get(key, "") for key in ("supplier", "location", "product"))
            if not name:
                continue
            exact = resolve_activity(index, (name, location, product))
            if not exact:
                raise ValueError(f"Unresolved ledger input for {case['id']}: {database}, {name}, {location}, {product}")
            _, unit, code = exact
            amount = float(row["amount"]) * float(row["factor"])
            if not isfinite(amount) or not amount or unit != row["target_unit"]:
                raise ValueError(f"Inconsistent ledger unit or amount for {case['id']}: {row}")
            yield {
                "case_id": case["id"], "equipment": equipment, "database": database, "activity": name,
                "reference_product": product, "location": location, "unit": unit, "code": code,
                "amount_per_event_per_bundle": amount, "original_quantity_per_bundle": "",
                "quantity_basis": "Source ledger times its conversion and allocation factor", "ledger_stage": row["stage"],
                "ledger_label": row["label"], "evidence": row.get("decision") or row.get("evidence", ""),
            }


def timed_treatment(rows, life):
    """Retain evidence of service-age disposal without inferring purchase."""
    fields = ("equipment", "database", "name", "product", "location", "unit", "code", "inventory_role",
              "source_parent_code", "source_component_code", "material_basis_products", "material_basis_unit",
              "material_basis_quantity_per_bundle", "replacement_weights", "quantity_evidence", "source")
    for row in rows:
        if row["equipment"] not in life:
            continue
        years = [float(age) for age in row["replacement_lifetime_years"].split(",") if age]
        component_age = float(row["component_lifetime_years"] or 0)
        if row["stationary_stack_retirement"] == "True":
            clock = "Operating-hour-triggered stack removal"
        elif any(age < life[row["equipment"]] for age in years):
            clock = "Assigned pre-retirement service ages"
        elif 0 < component_age < life[row["equipment"]]:
            clock = "Single component age within asset life. Verify whether a new part is purchased."
        else:
            continue
        yield {
            **{field: row[field] for field in fields},
            "timing_basis": clock, "asset_lifetime_years": life[row["equipment"]],
            "source_replacement_ages": row["replacement_lifetime_years"], "component_age_years": component_age or "",
            "source_total_signed_replacement_demand_per_bundle": row["deferred_replacement_treatment_per_bundle"],
        }


def gap_note(equipment, groups):
    heat = {"industry", "residential", "services"}
    if heat.intersection(groups):
        if equipment.startswith("pump"):
            return "Service refrigeration, pumps, filters and controls. Confirm schedule and existing operating refrigerant makeup."
        if equipment == "waste_heat":
            return "Define ownership and maintenance of heat recovery exchangers and pumps. The recovered heat itself is a flow."
        return "Verify combustion, heat-transfer and electrical service tasks by design, plus cleaning, gaskets and control part lives."
    if "fuel" in groups or "hydrogen" in groups:
        return "Verify planned shutdowns, media and lining renewals, seals and rotating equipment at the selected plant."
    if "electricity" in groups:
        return "Verify service and major overhaul schedule for the reference plant, including use-dependent turbine and generator work."
    return "Verify powertrain-specific routine service and wear parts by distance or age, including battery and stack if fitted."


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [entry["database"] for entry in catalogue["databases"] if WINDOW[0] <= entry["year"] <= WINDOW[1]]
    anchor = next(db for db in databases if f"-{ANCHOR_SCENARIO}-{WINDOW[0]}-" in db)
    construction = RUN / "construction_mapping"
    retirement = RUN / "end_of_life"
    output = RUN / "maintenance"
    coverage = read(retirement / "retirement_coverage_summary.csv")
    projected = [row for row in coverage if int(row["new_installation_cohorts"])]
    life = {row["equipment"]: float(row["lifetime_years"]) for row in projected}
    groups = defaultdict(set)
    for row in projected:
        groups[row["equipment"]].add(row["group"])
    spec = yaml.safe_load((HERE / "maintenance_mapping.yaml").read_text())["cases"]
    pairs = list(case_pairs(spec, life))
    roots = [
        {"equipment": row["equipment"], "selector": (row["dataset"], row["location"], row["reference_product"]),
         "quantity": row["quantity_per_bundle"], "unit": row["lca_unit"]}
        for row in read(construction / "construction_components.csv")
        if row["equipment"] in life and row["reference_code"]
    ]
    first_fit = defaultdict(lambda: defaultdict(float))
    direct = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for row in read(construction / "initial_build_demands.csv"):
        amount = float(row["initial_amount_per_bundle"])
        first_fit[row["database"]][row["equipment"], row["input_code"]] += amount
        if amount > 0:
            direct[row["database"]][row["equipment"]][row["input_activity"]].append((row["input_code"], amount))
    retained = defaultdict(set)
    for row in read(retirement / "construction_demands.csv"):
        if row["role"] == "construction_component":
            retained[row["database"]].add((row["equipment"], row["code"]))
    service, providers = [], []
    for database in databases:
        index = dataset_index(database, {row["selector"][0] for row in roots})
        resolved = []
        roots_by_equipment = defaultdict(list)
        for row in roots:
            selected = resolve_activity(index, row["selector"])
            if not selected or selected[1] != row["unit"]:
                raise ValueError(f"Unavailable design in {database}: {row}")
            root = {**row, "code": selected[-1]}
            resolved.append(root)
            roots_by_equipment[root["equipment"]].append(root)
        service.extend(linked_modules(database, resolved, retained[database]))
        providers.extend(provider_rows(database, pairs, first_fit[database], roots_by_equipment, direct[database]))
    linked_editions = defaultdict(set)
    for row in service:
        key = (row["equipment"], row["root_activity"], row["input_parent"], row["activity"], row["location"])
        linked_editions[key].add(row["database"])
    if any(editions != set(databases) for editions in linked_editions.values()):
        raise ValueError("Named lifetime service link changes across projected editions. Review the affected design.")
    recipes = read(retirement / "retirement_recipes.csv")
    treatment = list(timed_treatment([row for row in recipes if row["database"] == anchor], life))
    evidence = defaultdict(list)
    for case, equipment, selectors, ledger in pairs:
        evidence[equipment].append(case)
    inventory_assets = {row["equipment"] for row in providers}
    linked_assets = {row["equipment"] for row in service}
    timed_assets = {row["equipment"] for row in treatment}
    verified_age_cases = {row["equipment"] for row in providers if row["amount_per_event_per_bundle"] != ""}
    cases = [
        {
            "equipment": equipment, "case_id": case["id"], "task": case["task"], "frequency": case["frequency"],
            "frequency_basis": case["basis"], "status": case["status"], "boundary_or_gap": case["note"],
            "source_ledger": case["ledger"][0] if "ledger" in case else "",
        }
        for case, equipment, _, _ in pairs
    ]
    rows_by_asset = Counter(row["equipment"] for row in projected)
    assets = [
        {
            "equipment": equipment, "groups": "; ".join(sorted(groups[equipment])),
            "stem_variables": rows_by_asset[equipment], "asset_lifetime_years": life[equipment],
            "case_ids": "; ".join(case["id"] for case in evidence[equipment]),
            "has_identified_supply_candidate": equipment in inventory_assets,
            "has_quantified_supply_candidate": equipment in verified_age_cases,
            "has_linked_lifetime_maintenance_module": equipment in linked_assets,
            "has_timed_treatment_evidence": equipment in timed_assets,
            "remaining_service_review": gap_note(equipment, groups[equipment]),
        }
        for equipment in sorted(life)
    ]
    variable_rows = [
        {
            **{key: row[key] for key in ("group", "stem_variable", "equipment", "new_installation_cohorts",
                                       "opening_stock_rows_excluded", "lifetime_years")},
            "scope": "New installations" if int(row["new_installation_cohorts"]) else
            "Opening stock only" if int(row["opening_stock_rows_excluded"]) else "No positive projected additions",
        }
        for row in coverage
    ]
    stacks = read(retirement / "stationary_stack_events.csv")
    fits = [row for row in stacks if int(row["stack_number"]) > 1]
    if any(int(row["fit_year"]) >= int(row["retirement_year"]) for row in fits):
        raise ValueError("Stack replacement is outside its service period")
    if {row["equipment"] for row in fits} - life.keys():
        raise ValueError("Stack replacement outside projected design scope")
    if any(row["design_database"] not in databases for row in fits):
        raise ValueError("Stack replacement has an unknown fit-year database")
    summary = {
        "brightway_project": catalogue["project"], "databases_checked": len(databases),
        "treatment_evidence_reference_database": anchor, "detailed_variables": len(coverage),
        "new_installation_variables": len(projected), "new_installation_designs": len(life),
        "new_installation_cohorts": sum(int(row["new_installation_cohorts"]) for row in projected),
        "opening_stock_only_variables": sum(row["scope"] == "Opening stock only" for row in variable_rows),
        "no_projected_additions_variables": sum(row["scope"] == "No positive projected additions" for row in variable_rows),
        "reviewed_case_definitions": len(spec), "design_case_pairs": len(cases),
        "designs_with_identified_supply": len(inventory_assets), "designs_with_quantified_supply": len(verified_age_cases),
        "designs_with_linked_lifetime_modules": len(linked_assets), "designs_with_timed_treatment": len(timed_assets),
        "designs_with_supply_or_linked_module": len(inventory_assets | linked_assets),
        "designs_with_no_case_module_or_timed_treatment": len(set(life) - {row["equipment"] for row in cases} - linked_assets - timed_assets),
        "existing_stationary_replacement_fits": len(fits),
        "stationary_replacement_fit_years": [min(int(row["fit_year"]) for row in fits), max(int(row["fit_year"]) for row in fits)],
    }
    output.mkdir(exist_ok=True)
    for name, rows in (
        ("coverage", variable_rows), ("asset_review", assets), ("cases", cases), ("procurement_inventories", providers),
        ("linked_lifetime_modules", service), ("timed_spent_part_routes", treatment), ("stationary_stack_fits", fits),
    ):
        write_csv(output / f"{name}.csv", rows)
    (output / "validation.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
