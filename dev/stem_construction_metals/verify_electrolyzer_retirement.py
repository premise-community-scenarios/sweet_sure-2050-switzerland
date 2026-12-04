"""Reconcile the CLIC operating exchanges with the separated retirement inventories."""

import json
from collections import Counter, defaultdict
from math import isclose

import bw2data as bd
import yaml

from audit_end_of_life import read_csv
from map_construction import HERE, RUN, WINDOW


def needs_equal(observed, expected):
    assert observed.keys() == expected.keys()
    for key, amount in observed.items():
        assert isclose(amount, expected[key], rel_tol=1e-10), (key, amount, expected[key])


def expand_treatment(provider, amount, assemblies, result):
    """Expand only the two CLIC assemblies whose treatment was separated."""
    if provider["name"] not in assemblies:
        result[provider.key[1]] += amount
        return
    production, = provider.production()
    assert production.input.key == provider.key and not list(provider.biosphere())
    scale = amount / production["amount"]
    for exchange in provider.technosphere():
        if exchange["amount"]:
            expand_treatment(exchange.input, scale * exchange["amount"], assemblies, result)


def construction_foreground(database, codes):
    """Check the purchased CLIC equipment and its children for duplicated treatment."""
    visited = set()
    pending = set(codes)
    while pending:
        code = pending.pop()
        visited.add(code)
        if code.startswith("clic-"):
            node = bd.get_node(database=database, code=code)
            pending.update(exc.input.key[1] for exc in node.technosphere()
                           if exc.input.key[0] == database and exc.input.key[1] not in visited and exc["amount"])
    return visited


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    designs = {entry["database"] for entry in catalogue["databases"] if WINDOW[0] <= entry["year"] <= WINDOW[1]}
    rules = {equipment: rule["operating_treatment"]
             for equipment, rule in yaml.safe_load((HERE / "end_of_life_mapping.yaml").read_text()).items()
             if "stack" in rule.get("operating_treatment", {})}
    construction = defaultdict(set)
    for row in read_csv(folder / "construction_demands.csv"):
        if row["equipment"] in rules:
            construction[row["equipment"], row["database"]].add(row["code"])
            assert row["role"] == "existing_first_build"
    for (_, database), codes in construction.items():
        codes.update(construction_foreground(database, codes))

    totals = defaultdict(lambda: defaultdict(float))
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] in rules:
            assert row["source"] == "operating_inventory_treatment"
            assert float(row["removed_from_construction_per_bundle"]) == 0
            assert row["inventory_role"] == "treatment"
            totals[row["equipment"], row["database"]][row["code"]] += (
                float(row["retirement_demand_per_bundle"]) + float(row["deferred_replacement_treatment_per_bundle"])
            )
    assert totals.keys() == {(equipment, database) for equipment in rules for database in designs}

    originals = defaultdict(lambda: defaultdict(float))
    roles = defaultdict(Counter)
    exclusions = [row for row in read_csv(folder / "operating_treatment_exclusions.csv") if row["equipment"] in rules]
    for row in exclusions:
        equipment, database = row["equipment"], row["database"]
        code, operation_code = row["code"], row["operation_code"]
        provider = bd.get_node(database=database, code=code)
        operation = bd.get_node(database=database, code=operation_code)
        assert operation["unit"] == "kilogram" and row["operation_name"] == operation["name"]
        assert row["operation_location"] == operation["location"]
        assert row["operation_product"] == operation["reference product"]
        assert row["operation_output_unit"] == operation["unit"]
        assert row["original_amount_per_unit_output"] == row["original_amount_per_kg_hydrogen"]
        assert row["amount_to_add_per_unit_output"] == row["amount_to_add_per_kg_hydrogen"]
        assert row["lifetime_output_per_bundle"] == row["lifetime_hydrogen_kg_per_bundle"]
        original, = [exc["amount"] for exc in operation.technosphere() if exc.input.key == provider.key]
        assert original == float(row["original_amount_per_kg_hydrogen"])
        assert original + float(row["amount_to_add_per_kg_hydrogen"]) == 0
        expected = original * float(row["lifetime_hydrogen_kg_per_bundle"])
        assert isclose(-expected, float(row["treatment_units_per_bundle"]), rel_tol=1e-10)
        assert code not in construction[equipment, database]
        rule = rules[equipment]
        assemblies = {rule["balance"][0], rule["assembly"][0]}
        key = equipment, database, operation_code
        roles[key][provider["name"]] += 1
        expand_treatment(provider, expected, assemblies, originals[key])

    assert {(equipment, database) for equipment, database, _ in originals} == totals.keys()
    for key, expected in originals.items():
        rule = rules[key[0]]
        assert roles[key] == Counter({rule["balance"][0]: 1, rule["stack"][0]: 1})
        needs_equal(totals[key[:2]], expected)

    cohorts = Counter()
    schedules = defaultdict(Counter)
    for row in read_csv(folder / "scheduled_retirement_demands.csv"):
        equipment = row["equipment"]
        if equipment not in rules:
            continue
        key = equipment, row["scenario"], row["stem_variable"], row["installation_year"]
        cohorts[key] += 1
        age = int(row["retirement_year"]) - int(row["installation_year"])
        if row["name"] == rules[equipment]["stack"][0]:
            schedules[key]["stack", age] += 1
        elif row["name"] == rules[equipment]["drives"][0]:
            schedules[key]["drives", age] += 1
    expected_ages = {
        "pem_initial": [7, 13, 18, 21],
        "soec_initial": [4, 6, 9, 11, 14, 16, 19, 21],
    }
    assert schedules.keys() == cohorts.keys()
    for key, actual in schedules.items():
        assert actual == Counter([("stack", age) for age in expected_ages[key[0]]] + [("drives", 11), ("drives", 21)])

    report = {
        "design_databases_checked": len(designs),
        "operating_inventories_reconciled": len(originals),
        "operating_exclusions_verified": len(exclusions),
        "construction_and_retirement_recipes_checked": len(totals),
        "cohorts_checked": len(cohorts),
        "cohorts_by_equipment": Counter(key[0] for key in cohorts),
        "stack_retirement_years_after_installation": expected_ages,
        "drive_retirement_years_after_installation": [11, 21],
    }
    (folder / "electrolyzer_retirement_validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
