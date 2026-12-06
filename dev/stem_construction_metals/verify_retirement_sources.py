"""Reconcile retirement transfers against the original inventory exchanges."""

from collections import defaultdict
from math import fsum, isclose, isfinite

import bw2data as bd
from bw2data.backends import ActivityDataset

from audit_recycling_credits import exchanges
from build_conventional_hybrid import archive_records


def verify_linked_sources(recipes):
    prefix = "CLIC archive "
    linked = [row for rows in recipes.values() for row in rows if row["source_amount_per_bundle"]]
    archives = {int(row["source_parent_code"].removeprefix(prefix)) for row in linked
                if row["source_parent_code"].startswith(prefix)}
    _, snapshots = archive_records(*archives) if archives else ({}, {})
    parents = defaultdict(set)
    for row in linked:
        if not row["source_parent_code"].startswith(prefix):
            parents[row["database"]].add(row["source_parent_code"])
    live_amounts = defaultdict(list)
    for database, codes in parents.items():
        for parent, provider_db, provider, kind, data in exchanges(database, codes, ("technosphere", "biosphere")):
            live_amounts[database, parent, provider_db, provider, kind].append(data["amount"])

    allowed = {}
    transferred = defaultdict(list)
    for row in linked:
        database, parent = row["database"], row["source_parent_code"]
        scale = float(row["source_parent_quantity_per_bundle"])
        original = float(row["source_amount_per_bundle"])
        if parent.startswith(prefix):
            snapshot = snapshots[int(parent.removeprefix(prefix))]["inventory_snapshot"]
            candidates = [ex["amount"] for ex in snapshot["exchanges"] if ex["type"] == "technosphere"
                          and (ex["name"], ex["reference product"], ex["location"], ex["unit"])
                          == (row["name"], row["product"], row["location"], row["unit"])]
        else:
            provider_db = row["biosphere_database"] or database
            kind = "biosphere" if row["inventory_role"] == "direct_emission" else "technosphere"
            candidates = live_amounts[database, parent, provider_db, row["code"], kind]
        matches = [raw for raw in candidates if isclose(raw * scale, original, rel_tol=1e-11, abs_tol=1e-14)]
        key = row["equipment"], database, row["source_component_code"], parent, row["code"], scale, original
        amount = float(row["removed_from_construction_per_bundle"]) + float(row["previously_excluded_per_bundle"])
        if not matches or not isfinite(scale) or scale <= 0 or not amount * original > 0:
            raise ValueError(f"Retirement amount differs from its source exchange: {key}")
        allowed[key] = fsum(abs(raw * scale) for raw in matches)
        transferred[key].append(abs(amount))
    for key, amounts in transferred.items():
        total = fsum(amounts)
        if total > allowed[key] and not isclose(total, allowed[key], rel_tol=1e-11, abs_tol=1e-14):
            raise ValueError(f"Retirement transfers exceed the original exchange: {key}")
    return {"recipe_lines": len(linked), "live_inventory_parents": sum(map(len, parents.values())),
            "archived_clic_records": len(archives)}


def select_activity(database, selector):
    name, location, product, unit = selector
    node = bd.get_node(database=database, name=name, location=location, product=product)
    if node["unit"] != unit:
        raise ValueError(f"Unexpected unit for {node.key}: {node['unit']}")
    return node


def verify_operating_transfers(exclusions, recipes, rules):
    deductions = defaultdict(list)
    for row in exclusions:
        database = row["database"]
        operation = select_activity(database, (row["operation_name"], row["operation_location"],
                                               row["operation_product"], row["operation_output_unit"]))
        provider = select_activity(database, (row["name"], row["location"], row["product"], row["unit"]))
        original, = [ex["amount"] for ex in operation.technosphere() if ex.input.key == provider.key]
        removed = -float(row["amount_to_add_per_unit_output"])
        output = float(row["lifetime_output_per_bundle"])
        quantity = float(row["treatment_units_per_bundle"])
        if (operation["code"] != row["operation_code"] or provider["code"] != row["code"]
                or not isclose(original, float(row["original_amount_per_unit_output"]), rel_tol=1e-11)
                or not original * removed > 0 or abs(removed) > abs(original)
                or not output > 0 or not isclose(abs(removed) * output, quantity, rel_tol=1e-9)):
            raise ValueError(f"Invalid operating retirement deduction for {operation.key}: {provider.key}")
        if operation["unit"] == "kilogram":
            assert (original, -removed, output) == tuple(float(row[field]) for field in (
                "original_amount_per_kg_hydrogen", "amount_to_add_per_kg_hydrogen", "lifetime_hydrogen_kg_per_bundle",
            ))
        deductions[row["equipment"], database].append((operation, provider, removed * output))

    operating_recipes = {
        key: [row for row in rows if row["source"] == "operating_inventory_treatment"]
        for key, rows in recipes.items() if rules[key[0]].get("operating_treatment")
    }
    assert deductions.keys() == operating_recipes.keys()
    for (equipment, database), rows in operating_recipes.items():
        rule = rules[equipment]["operating_treatment"]
        source = deductions[equipment, database]
        pairs = {(operation.key, provider.key) for operation, provider, _ in source}
        assert len(pairs) == len(source)
        expected = defaultdict(float)
        if "operation" in rule:
            (operation, provider, quantity), = source
            assert operation == select_activity(database, rule["operation"])
            assert provider == select_activity(database, rule["provider"])
            assert isclose(abs(quantity), rule["treatment_units_per_bundle"], rel_tol=1e-9)
            expected[provider["code"]] = quantity
        else:
            stack = select_activity(database, rule["stack"])
            balance = select_activity(database, rule["balance"])
            assembly = select_activity(database, rule["assembly"])
            prefix = rule["operation_name"]
            operation_nodes = ActivityDataset.select(ActivityDataset.code, ActivityDataset.name).where(
                ActivityDataset.database == database,
                ActivityDataset.location == rule["operation_location"],
                ActivityDataset.name.startswith(prefix),
            )
            operations = {(database, code) for code, name in operation_nodes.tuples()
                          if name == prefix or name.startswith(prefix + "_")}
            assert pairs == {(operation, provider.key) for operation in operations for provider in (stack, balance)}
            totals = {}
            for _, provider, quantity in source:
                assert provider.key not in totals or isclose(totals[provider.key], quantity, rel_tol=1e-9)
                totals[provider.key] = quantity
            expected[stack["code"]] = totals[stack.key]
            for ex in balance.technosphere():
                if not ex["amount"]:
                    continue
                if ex.input != assembly:
                    expected[ex.input["code"]] -= totals[balance.key] * ex["amount"]
                else:
                    for downstream in assembly.technosphere():
                        if downstream["amount"]:
                            expected[downstream.input["code"]] += totals[balance.key] * ex["amount"] * downstream["amount"]
        actual = defaultdict(float)
        for row in rows:
            actual[row["code"]] += float(row["retirement_demand_per_bundle"]) + float(row["deferred_replacement_treatment_per_bundle"])
        assert expected.keys() == actual.keys() and all(
            isclose(actual[code], quantity, rel_tol=1e-9) for code, quantity in expected.items()
        ), (equipment, database)
    return {"deductions": len(exclusions), "equipment_database_pairs": len(deductions)}
