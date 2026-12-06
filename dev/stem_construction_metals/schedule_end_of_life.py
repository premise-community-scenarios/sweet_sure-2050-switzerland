"""Compile reviewed retirement demands and separate them from first construction."""

import json
from collections import defaultdict
from csv import DictReader
from math import ceil, fsum, isclose, isfinite

import bw2data as bd
import yaml
from bw2data.backends import ActivityDataset

from audit_end_of_life import activity_fields, read_csv
from hybrid_retirement import HybridReferences
from map_construction import HERE, RUN, WINDOW, dataset_index, resolve_activity, write_csv
from stationary_stack_timing import load_full_load_hours, stack_retirements


def fixed_routes(rule):
    """Yield routes, resolving reusable groups relative to their component paths."""
    yield from rule.get("fixed", ())
    for group in rule.get("fixed_groups", ()):
        for route in group["routes"]:
            if material := route.get("material"):
                yield {**route, "material": {**material, "via": [*group["via"], *material.get("via", ())]}}
            else:
                if group["via"]:
                    raise ValueError(f"A component path requires a material basis: {route}")
                yield route
    for group in rule.get("first_build_materials", ()):
        yield from group


def activity(database, index, selector, unit):
    match = resolve_activity(index, selector)
    if not match or match[1] != unit:
        raise ValueError(f"Expected one {unit} provider for {selector} in {database}")
    return bd.get_node(database=database, code=match[2])


def signed_row(node, amount):
    production, = node.production()
    if production.input.key != node.key or not isfinite(amount) or production["amount"] * amount <= 0:
        raise ValueError(f"Demand {amount} is inconsistent with the reference flow of {node.key}")
    return activity_fields(node)


def retirement_provider(node, amount, cutoff_market=False):
    if cutoff_market:
        supply, = node.technosphere()
        cutoff = supply.input
        if supply["amount"] != 1 or any(node.biosphere()) or not cutoff["name"].endswith("Recycled Content cut-off"):
            raise ValueError(f"Expected a market exclusively supplied by its cut-off activity: {node.key}")
    else:
        cutoff = node
    if cutoff["name"].endswith("Recycled Content cut-off"):
        if amount >= 0 or any(cutoff.technosphere()) or any(cutoff.biosphere()):
            raise ValueError(f"Expected a burden-free outgoing scrap flow for {node.key}")
        return {**activity_fields(node), "inventory_role": "scrap_at_cutoff"}
    return {**signed_row(node, amount), "inventory_role": "treatment"}


def direct_emission(biosphere, selector, amount):
    name, *categories, unit = selector
    if not isfinite(amount) or amount <= 0:
        raise ValueError(f"Expected a positive direct emission for {selector}")
    node = bd.get_node(database=biosphere, name=name, categories=tuple(categories), unit=unit)
    return {"name": name, "product": "", "location": "", "unit": unit, "code": node.key[1],
            "inventory_role": "direct_emission", "biosphere_database": biosphere, "compartment": " / ".join(categories)}


def inputs(node):
    return [(exchange.input, exchange["amount"]) for exchange in node.technosphere()]


def follow_components(database, code, exchanges, quantity, via):
    if not via:
        yield code, exchanges, quantity
        return
    matches = [(provider, amount) for provider, amount in exchanges if provider["name"] == via[0]]
    if len({(node["reference product"], node["unit"]) for node, _ in matches}) > 1:
        raise ValueError(f"Ambiguous intermediate activity {via[0]} in {database}/{code}")
    for component, amount in matches:
        if amount <= 0 or component.key[0] != database:
            raise ValueError(f"Invalid intermediate component {component.key} in {code}")
        production, = component.production()
        if production.input.key != component.key or production["amount"] != 1:
            raise ValueError(f"Expected one reference unit for intermediate component {component.key}")
        yield from follow_components(database, component.key[1], inputs(component), quantity * amount, via[1:])


def component_branches(database, components, via):
    for source, exchanges, quantity in components:
        for parent, supplies, scale in follow_components(database, source, exchanges, quantity, via):
            yield source, parent, supplies, scale


def transferred_amounts(source, parent, scale, original, moved, deferred, link, already_excluded=False):
    removed = moved + deferred
    replacement_years = link.get("replacement_lifetime_years", "")
    replacement_weights = link.get("replacement_weights", [])
    if replacement_weights and (
        not isinstance(replacement_years, list) or len(replacement_weights) != len(replacement_years)
        or any(not isfinite(weight) or weight <= 0 for weight in replacement_weights)
    ):
        raise ValueError(f"Expected one positive weight per replacement year: {link}")
    if isinstance(replacement_years, list):
        replacement_years = ",".join(map(str, replacement_years))
    return {
        "source_component_code": source,
        "source_parent_code": parent,
        "source_parent_quantity_per_bundle": scale,
        "source_amount_per_bundle": original,
        "retained_in_construction_per_bundle": original - removed,
        "deferred_replacement_treatment_per_bundle": deferred,
        "retirement_demand_per_bundle": moved,
        "removed_from_construction_per_bundle": 0 if already_excluded else removed,
        "previously_excluded_per_bundle": removed if already_excluded else 0,
        "retirement_adjustment_per_bundle": 0,
        "material_basis_products": "",
        "material_basis_unit": "",
        "material_basis_quantity_per_bundle": "",
        "material_fraction": "",
        "component_lifetime_years": link.get("component_lifetime_years", ""),
        "stationary_stack_retirement": False,
        "replacement_lifetime_years": str(replacement_years),
        "replacement_weights": ",".join(map(str, replacement_weights)),
        "quantity_evidence": link.get("quantity_evidence", ""),
        "source": "already_excluded_reference" if already_excluded else "linked_construction_exchange",
    }


def linked_retirement(database, components, links, already_excluded=False):
    """Keep the path scale when a treatment is bundled into an upstream component."""
    for link in links:
        found = set()
        final = link.get("final_fraction", 1)
        replacement = link.get("replacement_fraction", 0)
        unscheduled = 1 - link["scheduled_fraction"] if "scheduled_fraction" in link else link.get("rerouted_fraction", 0)
        if final < 0 or replacement < 0 or not 0 < final + replacement <= 1:
            raise ValueError(f"Invalid retirement split: {link}")
        if not 0 <= unscheduled <= 1 or (unscheduled and not final):
            raise ValueError(f"Invalid share of final treatment scheduled: {link}")
        if "replacement_lifetime_years" in link and not replacement:
            raise ValueError(f"Replacement timing requires a replacement fraction: {link}")
        for source, parent, supplies, scale in component_branches(database, components, link.get("via", ())):
            exchanges = [(provider, amount) for provider, amount in supplies if provider["reference product"] in link["products"]]
            if "expected_amount" in link and not isclose(
                fsum(amount for _, amount in exchanges), link["expected_amount"], rel_tol=1e-12
            ):
                raise ValueError(f"Mixed-stage input differs from the reviewed coefficient in {database}/{parent}: {link}")
            if expected_material := link.get("expected_material"):
                _, unit, quantity = material_basis(database, expected_material, [(parent, supplies, scale)], (), ())
                if any(provider["unit"] != unit for provider, _ in exchanges) or not isclose(
                    fsum(-amount * scale for _, amount in exchanges), quantity, rel_tol=1e-12,
                ):
                    raise ValueError(f"Linked disposal differs from the installed quantity in {database}/{parent}: {link}")
            for provider, amount in exchanges:
                product = provider["reference product"]
                if provider.key[0] != database:
                    raise ValueError(f"Retirement provider belongs to a different database: {provider.key}")
                found.add(product)
                original = amount * scale
                moved = original * final
                deferred = original * replacement
                # Cancel the selected embedded share, including any corrected or separately modeled amount.
                adjusted = -moved * unscheduled
                if material := link.get("scheduled_material"):
                    if len(exchanges) != 1 or final != 1 or replacement or unscheduled:
                        raise ValueError(f"Material-based separation needs one complete linked waste flow: {link}")
                    _, unit, quantity = material_basis(database, material, [(parent, supplies, scale)], (), ())
                    if provider["unit"] != unit or not moved < -quantity < 0:
                        raise ValueError(f"Invalid material-based retirement amount in {database}/{parent}: {link}")
                    adjusted = -quantity - moved
                transfer = transferred_amounts(source, parent, scale, original, moved, deferred, link, already_excluded)
                transfer["retirement_demand_per_bundle"] += adjusted
                transfer["retirement_adjustment_per_bundle"] = adjusted
                yield {
                    **retirement_provider(provider, moved or deferred, link.get("cutoff_market", False)),
                    **transfer,
                }
        if found != set(link["products"]):
            raise ValueError(f"Missing linked retirement products in {database}: {set(link['products']) - found} via {link.get('via', ())}")


def linked_emissions(database, biosphere, components, links):
    """Remove the documented disposal share from the original direct emission."""
    for link in links:
        expected, retained = link["expected_amount"], link["retain"]
        fields = direct_emission(biosphere, link["biosphere_flow"], expected - retained)
        branches = list(component_branches(database, components, link.get("via", ())))
        if not branches or retained < 0:
            raise ValueError(f"Missing or invalid direct retirement emission in {database}: {link}")
        for source, parent, _, scale in branches:
            exchanges = [ex["amount"] for ex in bd.get_node(database=database, code=parent).biosphere()
                         if ex.input.key == (biosphere, fields["code"])]
            if len(exchanges) != 1 or not isclose(exchanges[0], expected, rel_tol=5e-7):
                raise ValueError(f"Direct emission differs from the reviewed coefficient in {database}/{parent}: {link}")
            original = exchanges[0] * scale
            moved = original - retained * scale
            if moved <= 0:
                raise ValueError(f"Expected a positive disposal share for {fields['name']} in {database}/{parent}")
            yield {**fields, **transferred_amounts(source, parent, scale, original, moved, 0, link)}


def material_basis(database, material, components, build, ledger, *, signed=False):
    """Read mass or volume of installed material, excluding fabrication services."""
    products = set(material["products"])
    if material.get("from_ledger"):
        inputs_by_unit = [(label, "kilogram", next(iter(ledger[label]))) for label in products if len(ledger.get(label, ())) == 1]
    elif material.get("from_build"):
        inputs_by_unit = [
            (row["product"], row["unit"], row["demand_per_bundle"])
            for row in build if row["role"] == "existing_first_build" and row["product"] in products
        ]
    else:
        via = material.get("via", ())
        if material.get("from_build_component"):
            components = [(row["code"], [(bd.get_node(database=database, code=row["code"]), row["demand_per_bundle"])], 1)
                          for row in build if row["role"] == "existing_first_build" and row["name"] == via[0]]
        inputs_by_unit = [
            (provider["reference product"], provider["unit"], scale * amount)
            for source, exchanges, quantity in components
            for _, supplies, scale in follow_components(database, source, exchanges, quantity, via)
            for provider, amount in supplies if provider["reference product"] in products
        ]
    found = {product for product, _, _ in inputs_by_unit}
    if not found or (material.get("require_all", True) and found != products):
        raise ValueError(f"Missing material products in {database}: {products - found}")
    unit = material.get("unit", "kilogram")
    if any(input_unit != unit or not isfinite(amount) or (not signed and amount <= 0)
           for _, input_unit, amount in inputs_by_unit):
        raise ValueError(f"Invalid {unit} amounts for material products {found} in {database}")
    return sorted(found), unit, fsum(amount for _, _, amount in inputs_by_unit)


def separate_amounts(amount, final_fraction, replacement_ages, evidence, component_lifetime=""):
    return {
        "source_component_code": "",
        "source_parent_code": "",
        "source_parent_quantity_per_bundle": "",
        "source_amount_per_bundle": "",
        "retained_in_construction_per_bundle": "",
        "deferred_replacement_treatment_per_bundle": amount * (1 - final_fraction),
        "retirement_demand_per_bundle": amount * final_fraction,
        "removed_from_construction_per_bundle": 0,
        "previously_excluded_per_bundle": "",
        "retirement_adjustment_per_bundle": 0,
        "material_basis_products": "",
        "material_basis_unit": "",
        "material_basis_quantity_per_bundle": "",
        "material_fraction": "",
        "component_lifetime_years": component_lifetime,
        "stationary_stack_retirement": False,
        "replacement_lifetime_years": ",".join(map(str, replacement_ages)),
        "replacement_weights": "",
        "quantity_evidence": evidence,
    }


def normalized_scrap_processes(database, index, biosphere, rules):
    """Read process inputs and emissions per kg of scrap entering treatment."""
    processes = {}
    for product, rule in rules.items():
        *selector, unit = rule["provider"]
        source = activity(database, index, selector, unit)
        signed_row(source, 1)
        exchanges = list(source.technosphere())
        feed, = [exchange for exchange in exchanges if exchange.input["reference product"] == product]
        quantity = feed["amount"]
        if not isfinite(quantity) or quantity <= 0 or feed.input["unit"] != "kilogram":
            raise ValueError(f"Expected a positive scrap feed in kilograms for {source.key}")
        if any(exchange["type"] == "substitution" for exchange in source.exchanges()):
            raise ValueError(f"Unexpected substitution in the reviewed process {source.key}")
        feed_provider = feed.input
        if rule.get("replace_feed_market_freight"):
            cutoff, = [e for e in feed_provider.technosphere()
                       if e.input["name"].endswith("Recycled Content cut-off")]
            if (cutoff["amount"] != 1 or cutoff.input["reference product"] != product or not rule.get("freight")
                    or any(e["type"] == "substitution" for e in feed_provider.exchanges())
                    or any(feed_provider.biosphere()) or any(
                        e.input.key != cutoff.input.key and (e["amount"] <= 0
                        or not e.input["reference product"].startswith("transport, freight"))
                        for e in feed_provider.technosphere()
                    )):
                raise ValueError(f"Expected a cut-off feed market and positive freight only for {source.key}")
            feed_provider = cutoff.input
        cutoff_market = not feed_provider["name"].endswith("Recycled Content cut-off")
        retirement_provider(feed_provider, -quantity, cutoff_market)
        burdens = []
        evidence = rule["quantity_evidence"]
        for exchange in exchanges:
            if exchange == feed or not exchange["amount"]:
                continue
            amount = exchange["amount"]
            provider = exchange.input
            fields = retirement_provider(provider, amount)
            if fields["inventory_role"] != "treatment" or provider.key[0] != database:
                raise ValueError(f"Expected an in-database treatment burden for {source.key}: {provider.key}")
            burdens.append((fields, amount / quantity, evidence))
        for exchange in source.biosphere():
            if exchange["amount"]:
                flow = exchange.input
                fields = direct_emission(biosphere, (flow["name"], *flow["categories"], flow["unit"]), exchange["amount"])
                if (fields["biosphere_database"], fields["code"]) != flow.key:
                    raise ValueError(f"Biosphere flow differs from the reviewed process {source.key}: {flow.key}")
                burdens.append((fields, exchange["amount"] / quantity, evidence))
        if not burdens:
            raise ValueError(f"No treatment burdens in {source.key}")
        if freight := rule.get("freight"):
            if any(e["amount"] and e.input["reference product"].startswith("transport, freight") for e in exchanges):
                raise ValueError(f"Freight is already present in the scrap treatment {source.key}")
            for route in freight:
                *selector, unit = route["provider"]
                per_kg = route["ton_kilometers_per_kg"]
                if unit != "ton kilometer" or not isfinite(per_kg) or per_kg <= 0:
                    raise ValueError(f"Invalid freight per kg of {product}: {route}")
                provider = activity(database, index, selector, unit)
                burdens.append(({**signed_row(provider, per_kg), "inventory_role": "treatment"},
                                per_kg, route["quantity_evidence"]))
        processes[product] = source.key[1], burdens, rule.get("equipment")
    return processes


def scrap_processing_recipes(equipment, treatment, processes):
    """Apply the process requirements at the same times as the physical scrap handoff."""
    for row in treatment:
        product = row["product"]
        if row["inventory_role"] != "scrap_at_cutoff" or product not in processes:
            continue
        source, burdens, equipment_scope = processes[product]
        if equipment_scope and equipment not in equipment_scope:
            continue
        final = -row["retirement_demand_per_bundle"]
        deferred = -row["deferred_replacement_treatment_per_bundle"]
        if min(final, deferred) < 0 or final + deferred <= 0 or row["unit"] != "kilogram":
            raise ValueError(f"Expected an outgoing scrap mass for {product}")
        for fields, factor, evidence in burdens:
            yield {
                **fields,
                **separate_amounts(0, 1, (), evidence, row["component_lifetime_years"]),
                "source_parent_code": source,
                "retirement_demand_per_bundle": final * factor,
                "deferred_replacement_treatment_per_bundle": deferred * factor,
                "replacement_lifetime_years": row["replacement_lifetime_years"],
                "replacement_weights": row["replacement_weights"],
                "stationary_stack_retirement": row["stationary_stack_retirement"],
                "material_basis_products": product,
                "material_basis_unit": "kilogram",
                "material_basis_quantity_per_bundle": final + deferred,
                "material_basis_adjustment_per_bundle": "",
                "source": "scrap_processing",
                "biosphere_database": fields.get("biosphere_database", ""),
                "compartment": fields.get("compartment", ""),
            }


def operating_exclusion(operation, provider, original, adjustment, output, quantity):
    """Describe a per-output deduction scoped to operation of the modeled cohorts."""
    hydrogen = operation["unit"] == "kilogram"
    return {
        "operation_name": operation["name"], "operation_location": operation["location"],
        "operation_product": operation["reference product"], "operation_code": operation.key[1],
        **activity_fields(provider),
        "original_amount_per_kg_hydrogen": original if hydrogen else "",
        "amount_to_add_per_kg_hydrogen": adjustment if hydrogen else "",
        "lifetime_hydrogen_kg_per_bundle": output if hydrogen else "",
        "treatment_units_per_bundle": quantity,
        "operation_output_unit": operation["unit"], "original_amount_per_unit_output": original,
        "amount_to_add_per_unit_output": adjustment, "lifetime_output_per_bundle": output,
    }


def transfer_operating_share(database, index, settings):
    """Move a retirement exchange or part of it out of cohort operation."""
    *selector, unit = settings["operation"]
    operation = activity(database, index, selector, unit)
    *selector, unit = settings["provider"]
    provider = activity(database, index, selector, unit)
    original, = [amount for node, amount in inputs(operation) if node.key == provider.key]
    quantity = settings["treatment_units_per_bundle"]
    if construction := settings.get("paired_construction"):
        *selector, unit = construction
        build = activity(database, index, selector, unit)
        installed, = [amount for node, amount in inputs(operation) if node.key == build.key]
        if original <= 0 or quantity != 1 or not isclose(installed, original, rel_tol=1e-9, abs_tol=0):
            raise ValueError(f"Expected one dismantling service per constructed unit in {operation.key}")
        output = 1 / original
        demand, adjustment = quantity, -original
    else:
        output = settings["lifetime_output_per_bundle"]
        demand, adjustment = -quantity, quantity / output
        if not isclose(original, settings["expected_original_amount"], rel_tol=1e-7) or not 0 < adjustment < -original:
            raise ValueError(f"Invalid retirement share of the operating exchange {provider.key} in {operation.key}")
    recipe = {
        **retirement_provider(provider, demand),
        **separate_amounts(demand, 1, (), settings["quantity_evidence"]),
        "biosphere_database": "", "compartment": "",
        "source": "operating_inventory_treatment", "source_component_code": operation.key[1],
        "source_parent_code": operation.key[1],
    }
    return [recipe], [operating_exclusion(operation, provider, original, adjustment, output, quantity)]


def operating_retirement(database, index, lifetime, settings):
    """Schedule treatment previously assigned to operating activities."""
    if "operation" in settings:
        return transfer_operating_share(database, index, settings)
    stack, balance, assembly, converter, drives = (
        activity(database, index, settings[key][:3], settings[key][3])
        for key in ("stack", "balance", "assembly", "converter", "drives")
    )
    output_kg = settings["lifetime_output_kg"]
    annual_hours, stack_hours = settings["annual_operating_hours"], settings["stack_lifetime_hours"]
    count = ceil(lifetime * annual_hours / stack_hours)
    stack_ages = [ceil(event * stack_hours / annual_hours) for event in range(1, count)]
    drive_ages = list(range(settings["drive_lifetime_years"], lifetime, settings["drive_lifetime_years"]))
    operation_name = settings["operation_name"]
    operation_nodes = ActivityDataset.select(ActivityDataset.code, ActivityDataset.name).where(
        ActivityDataset.database == database, ActivityDataset.location == settings["operation_location"],
        ActivityDataset.name.startswith(operation_name),
    )
    exclusions = []
    for code, name in operation_nodes.tuples():
        if name != operation_name and not name.startswith(operation_name + "_"):
            continue
        operation = bd.get_node(database=database, code=code)
        if operation["unit"] != "kilogram":
            raise ValueError(f"Expected hydrogen production per kilogram in {operation.key}")
        for provider, quantity in ((stack, count), (balance, 1)):
            original, = [amount for node, amount in inputs(operation) if node.key == provider.key]
            if not isclose(original * output_kg, -quantity, rel_tol=1e-9):
                raise ValueError(f"Retirement treatment count differs from {provider.key} in {operation.key}")
            exclusions.append(operating_exclusion(operation, provider, original, -original, output_kg, quantity))
    if not exclusions:
        raise ValueError(f"Missing hydrogen production inventory for {balance.key}")

    def split_inputs(parent):
        # These CLIC assemblies only delegate treatment. Expansion must preserve their entire inputs.
        production, = parent.production()
        exchanges = [(provider, amount) for provider, amount in inputs(parent) if amount]
        if production.input.key != parent.key or production["amount"] != -1 or any(parent.biosphere()) or any(
            provider.key[0] != database or amount >= 0 for provider, amount in exchanges
        ):
            raise ValueError(f"Expected only waste treatment inputs in {parent.key}")
        return exchanges

    def recipe(provider, amount, source, parent, ages=()):
        return {
            **retirement_provider(provider, amount),
            **separate_amounts(amount, 1 / (len(ages) + 1), ages, settings["quantity_evidence"]),
            "biosphere_database": "", "compartment": "",
            "source": "operating_inventory_treatment",
            "source_component_code": source.key[1], "source_parent_code": parent.key[1],
        }

    balance_inputs = split_inputs(balance)
    quantity, = [amount for provider, amount in balance_inputs if provider.key == assembly.key]
    if quantity != -1 or {provider.key: amount for provider, amount in split_inputs(assembly)} != {
        converter.key: -1, drives.key: -1,
    }:
        raise ValueError(f"Expected one converter and one lifetime drive treatment kit in {balance.key}")
    rows = [recipe(stack, -count, stack, stack, stack_ages), recipe(converter, -1, balance, assembly),
            recipe(drives, -1, balance, assembly, drive_ages)]
    rows.extend(recipe(provider, amount, balance, balance) for provider, amount in balance_inputs
                if provider.key != assembly.key)
    return rows, exclusions


def compile_recipes(database, index, equipment, rule, components, custom_build, hybrid_references, biosphere=None, ledger=None):
    """Return construction demands and the retirement transfers for one bundle."""
    build = []
    treatment = []
    embedded_inputs = set()
    source_components = []
    for component in components:
        selector = (component["dataset"], component["location"], component["reference_product"])
        source = activity(database, index, selector, component["lca_unit"])
        quantity = float(component["quantity_per_bundle"])
        exchanges = inputs(source)
        source_components.append((source.key[1], exchanges, quantity))
        if not custom_build:
            build.append({**signed_row(source, quantity), "demand_per_bundle": quantity,
                          "role": "construction_component"})
        embedded_inputs.update(provider.key for provider, _ in exchanges)
    links = rule.get("linked", [])
    first_build_materials = rule.get("first_build_materials")
    custom_sources = []
    for row in custom_build:
        provider = bd.get_node(database=database, code=row["input_code"])
        amount = float(row["initial_amount_per_bundle"])
        if amount:
            build.append({**activity_fields(provider), "demand_per_bundle": amount, "role": "existing_first_build"})
            embedded_inputs.add(provider.key)
            if (links or first_build_materials) and amount > 0:
                custom_sources.append((provider.key[1], [(provider, amount)], 1))
    if first_build_materials and not custom_sources:
        raise ValueError(f"Missing first-build material inputs for {equipment}")
    vehicle_rule = rule.get("custom_vehicle")
    excluded_reference = rule.get("excluded_reference")
    if vehicle_rule:
        if not custom_build or source_components:
            raise ValueError(f"Expected an independent initial build for {equipment}")
        base = activity(database, index, vehicle_rule["base_vehicle"], "unit") if "base_vehicle" in vehicle_rule else None
        settings = {**vehicle_rule, "lifetime_years": rule["lifetime_years"]}
        reference, reference_id = hybrid_references.resolve(equipment, settings, base)
        hybrid_references.verify_build(database, equipment, settings, reference, build)
        names = {link["via"][0] for link in links if link.get("via")}
        products = {product for link in links if not link.get("via") for product in link["products"]}
        root_inputs = inputs(base) if base is not None else [
            (activity(database, index, (ex["name"], ex["location"], ex["reference product"]), ex["unit"]), ex["amount"])
            for ex in reference if ex["name"] in names or ex["reference product"] in products
        ]
        source_components = [(reference_id, root_inputs, 1)]
    elif excluded_reference:
        if not custom_build or source_components or not links:
            raise ValueError(f"Expected a separate first-build workbook and linked source for {equipment}")
        *selector, unit = excluded_reference
        source = activity(database, index, selector, unit)
        source_components = [(source.key[1], inputs(source), 1)]
    elif custom_build and links:
        if any(not link.get("via") for link in links):
            raise ValueError(f"Specify a component path to trace disposal in the first-build recipe for {equipment}")
        source_components = custom_sources
    treatment.extend(linked_retirement(database, source_components, links, bool(vehicle_rule or excluded_reference)))
    if rule.get("linked_biosphere"):
        if custom_build:
            raise ValueError(f"Trace direct emissions through the custom first-build recipe for {equipment}")
        treatment.extend(linked_emissions(database, biosphere, source_components, rule["linked_biosphere"]))
    for row in treatment:
        if excluded_reference and (database, row["code"]) in embedded_inputs:
            raise ValueError(f"Previously excluded treatment appears in the first-build workbook for {equipment}: {row['code']}")
        removed = row["removed_from_construction_per_bundle"]
        if removed:
            fields = {field: row[field] for field in ("name", "product", "location", "unit", "code")}
            if row["inventory_role"] == "direct_emission":
                fields.update({field: row[field] for field in (
                    "biosphere_database", "compartment", "source_parent_code", "source_parent_quantity_per_bundle",
                )})
                role = "remove_embedded_emission"
            else:
                role = "remove_embedded_retirement"
            build.append({**fields, "demand_per_bundle": -removed, "role": role})
    for product, adjustment in rule.get("retirement_adjustments", {}).items():
        row, = [r for r in treatment if r["product"] == product and r["inventory_role"] == "scrap_at_cutoff"]
        if adjustment <= 0 or row["retirement_demand_per_bundle"] + adjustment >= 0:
            raise ValueError(f"Invalid component substitution for {equipment}: {product}")
        row["retirement_demand_per_bundle"] += adjustment
        row["retirement_adjustment_per_bundle"] = adjustment
    assigned_materials = defaultdict(float)
    material_sources = custom_sources if first_build_materials else source_components
    for flow in fixed_routes(rule):
        material = flow.get("material")
        basis_products, basis_unit, basis_quantity, fraction = [], "", "", ""
        basis_adjustment = ""
        if material:
            basis_products, basis_unit, basis_quantity = material_basis(database, material, material_sources, build, ledger)
            if adjustment := material.get("signed_adjustment"):
                _, adjustment_unit, basis_adjustment = material_basis(
                    database, adjustment, material_sources, build, ledger, signed=True,
                )
                basis_adjustment *= adjustment.get("signed_factor", 1)
                basis_quantity += basis_adjustment
                if adjustment_unit != basis_unit or basis_quantity <= 0:
                    raise ValueError(f"Invalid net material quantity for {equipment}: {material}")
            fraction = material.get("fraction", 1)
            if not 0 < fraction <= 1:
                raise ValueError(f"Invalid retirement fraction for {equipment}: {fraction}")
            if not material.get("per_feed"):
                for product in basis_products:
                    source = tuple(material.get("via", ())), material.get("from_build", False), product
                    assigned_materials[source] += fraction
                    if assigned_materials[source] > 1 + 1e-12:
                        raise ValueError(f"Retirement routes exceed the installed amount of {product} for {equipment}")
            amount = basis_quantity * fraction * material.get("signed_factor", -1)
        elif "quantity_from_build_product" in flow:
            product = flow["quantity_from_build_product"]
            amounts = [row["demand_per_bundle"] for row in build if row["product"] == product]
            if not amounts or min(amounts) <= 0:
                raise ValueError(f"Missing installed amount of {product} for {equipment}")
            amount = fsum(amounts) * flow.get("amount_per_build_unit", -1)
        else:
            amount = flow["amount"]
        component_lifetime = flow.get("component_lifetime_years", "")
        if isinstance(component_lifetime, str) and component_lifetime:
            component_lifetime = rule["component_lifetimes"][component_lifetime]
        replacement_ages = flow.get("replacement_lifetime_years", ())
        final_fraction = flow.get("final_fraction", 1)
        if flow.get("repeat_until_asset_retirement"):
            lifetime = rule["lifetime_years"]
            if (not material or type(component_lifetime) is not int or not 0 < component_lifetime
                    or type(lifetime) is not int or lifetime <= 0 or replacement_ages or final_fraction != 1):
                raise ValueError(f"Expected one material-based service interval for {equipment}: {flow}")
            replacement_ages = tuple(range(component_lifetime, lifetime, component_lifetime))
            # Keep the final set whole and apply wear only over its actual time in service.
            final_service = lifetime - len(replacement_ages) * component_lifetime
            remaining = 1 - (1 - fraction) * final_service / component_lifetime
            final_equivalent = remaining / fraction
            amount *= final_equivalent + len(replacement_ages)
            final_fraction = final_equivalent / (final_equivalent + len(replacement_ages))
            component_lifetime = lifetime
        if not 0 < final_fraction <= 1 or bool(replacement_ages) != (final_fraction < 1):
            raise ValueError(f"Expected a final share and timed replacement share for {equipment}: {flow}")
        if "biosphere_flow" in flow:
            fields = direct_emission(biosphere, flow["biosphere_flow"], amount)
        elif "material_handoff" in flow:
            name, location, *products = flow["material_handoff"]
            reference_product, = products or basis_products
            if (material and basis_unit != "kilogram") or not isfinite(amount) or amount >= 0:
                raise ValueError(f"Expected an outgoing material mass for {equipment}: {flow}")
            fields = {"name": name, "product": reference_product, "location": location, "unit": "kilogram",
                      "code": "", "inventory_role": "material_handoff"}
        else:
            *selector, unit = flow["provider"]
            provider = activity(database, index, selector, unit)
            if flow.get("expect_empty") and (any(provider.technosphere()) or any(provider.biosphere())):
                raise ValueError(f"Expected an empty provider for separately inventoried treatment: {provider.key}")
            fields = retirement_provider(provider, amount, flow.get("cutoff_market", False))
            if retained := flow.get("retained_construction_inputs"):
                # Distinct construction and retirement services can use the same supplier.
                observed = defaultdict(float)
                if custom_build:
                    for row in build:
                        if row["role"] == "existing_first_build" and row["code"] == provider.key[1]:
                            observed[row["product"]] += row["demand_per_bundle"]
                else:
                    for code, exchanges, _ in source_components:
                        for supplier, quantity in exchanges:
                            if supplier.key == provider.key:
                                component = bd.get_node(database=database, code=code)
                                observed[component["reference product"]] += quantity
                if (fields["inventory_role"] != "treatment" or observed.keys() != retained.keys()
                        or any(not isclose(observed[product], quantity, rel_tol=1e-7)
                               for product, quantity in retained.items())):
                    raise ValueError(f"Unexpected factory exchange for {equipment}: {provider.key} {dict(observed)}")
            elif provider.key in embedded_inputs:
                # The same empty scrap provider can receive fabrication offcuts and the net installed metal.
                offcuts = (material or {}).get("signed_adjustment", {})
                if (fields["inventory_role"] != "scrap_at_cutoff" or not offcuts.get("from_ledger")
                        or offcuts["products"] != [provider["name"]] or basis_adjustment >= 0):
                    raise ValueError(f"Separately mapped treatment appears in construction for {equipment}: {provider.key}")
        treatment.append({
            **fields,
            **separate_amounts(amount, final_fraction, replacement_ages, flow.get("quantity_evidence", ""),
                               component_lifetime),
            "material_basis_products": "; ".join(basis_products),
            "material_basis_unit": basis_unit,
            "material_basis_quantity_per_bundle": basis_quantity,
            "material_basis_adjustment_per_bundle": basis_adjustment,
            "material_fraction": fraction,
            "stationary_stack_retirement": flow.get("stationary_stack_retirement", False),
            "source": ("material_input_proxy" if material else
                       "already_excluded" if flow.get("already_excluded_from_build", rule.get("already_excluded_from_build"))
                       else "separate_inventory"),
        })
    for row in treatment:
        row.setdefault("biosphere_database", "")
        row.setdefault("compartment", "")
        row.setdefault("material_basis_adjustment_per_bundle", "")
    return build, treatment


def main():
    mapping = RUN / "construction_mapping"
    crosswalk = read_csv(mapping / "stem_construction_crosswalk.csv")
    rules = yaml.safe_load((HERE / "end_of_life_mapping.yaml").read_text())
    scrap_rules = yaml.safe_load((HERE / "end_of_life_scrap_processing.yaml").read_text())
    indexed = {row["stem_variable"]: row for row in crosswalk}
    active = {row["equipment"] for row in crosswalk if row["has_positive_additions"] == "True"}
    if rules.keys() - active:
        raise ValueError(f"Unknown active equipment in retirement mapping: {rules.keys() - active}")
    treatment_rules = {equipment: rule for equipment, rule in rules.items()
                       if any(rule.get(field) for field in (
                           "fixed", "first_build_materials", "linked", "linked_biosphere", "operating_treatment",
                       ))}
    ledgers = {}
    for equipment, rule in treatment_rules.items():
        has_stack_recipe = any(flow.get("stationary_stack_retirement") for flow in fixed_routes(rule))
        if has_stack_recipe != bool(rule.get("stack_lifetime_hours")):
            raise ValueError(f"Stationary stack treatment and service hours must be specified together for {equipment}")
        if ledger := rule.get("material_ledger"):
            inputs_by_label = defaultdict(list)
            stages = ledger.get("stages") or [ledger["stage"]]
            target_unit = ledger.get("target_unit")
            unit = target_unit or ledger.get("unit", "kg component")
            unit_field = "target_unit" if target_unit else "unit"
            with (RUN / ledger["file"]).open(newline="", encoding="utf-8") as stream:
                for record in DictReader(stream, delimiter="\t"):
                    if record["stage"] in stages and record[unit_field] == unit:
                        # Component masses already describe finished parts. Purchase masses still need their scale.
                        factor = float(record["factor"]) if unit == "kilogram" else 1
                        label = f"{record['stage']}: {record['label']}" if target_unit else record["label"]
                        inputs_by_label[label].append(float(record["amount"]) * factor)
            # Some construction labels group distinct ingredients in the same installed charge.
            ledgers[equipment] = {
                label: {fsum(amounts)} if ledger.get("sum_matching_inputs") else set(amounts)
                for label, amounts in inputs_by_label.items()
            }
    vehicle_rules = {equipment: rule["custom_vehicle"] for equipment, rule in treatment_rules.items() if "custom_vehicle" in rule}
    hybrid_references = HybridReferences(vehicle_rules) if vehicle_rules else None
    components = defaultdict(list)
    for row in read_csv(mapping / "construction_components.csv"):
        if row["equipment"] in treatment_rules:
            components[row["equipment"]].append(row)
    custom_build = defaultdict(list)
    for row in read_csv(mapping / "initial_build_demands.csv"):
        if row["equipment"] in treatment_rules:
            custom_build[row["equipment"], row["database"]].append(row)
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    databases = [row for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]]
    names = {component["dataset"] for rows in components.values() for component in rows}
    names.update(flow["provider"][0] for rule in treatment_rules.values() for flow in fixed_routes(rule) if "provider" in flow)
    names.update(rule["provider"][0] for rule in scrap_rules.values())
    names.update(route["provider"][0] for rule in scrap_rules.values() for route in rule.get("freight", ()))
    names.update(rule["excluded_reference"][0] for rule in treatment_rules.values() if "excluded_reference" in rule)
    names.update(selector[0] for rule in treatment_rules.values()
                 for selector in rule.get("operating_treatment", {}).values() if isinstance(selector, list))
    for rule in vehicle_rules.values():
        if "base_vehicle" in rule:
            names.add(rule["base_vehicle"][0])
        else:
            names.update(ex["name"] for ex in hybrid_references.archive[rule["archive_record"]]["inventory_snapshot"]["exchanges"]
                         if ex["type"] == "technosphere")
    bd.projects.set_current(catalogue["project"], writable=False)
    build_demands = []
    retirement_demands = []
    operation_exclusions = []
    recipes = {}
    processed_scrap = defaultdict(set)
    for record in databases:
        database = record["database"]
        biosphere, = record["dependencies"]
        index = dataset_index(database, names)
        scrap_processes = normalized_scrap_processes(database, index, biosphere, scrap_rules)
        for equipment, rule in treatment_rules.items():
            build, treatment = compile_recipes(
                database, index, equipment, rule, components[equipment], custom_build[equipment, database],
                hybrid_references, biosphere, ledgers.get(equipment),
            )
            if settings := rule.get("operating_treatment"):
                extra, exclusions = operating_retirement(database, index, rule["lifetime_years"], settings)
                treatment.extend(extra)
                operation_exclusions.extend({"equipment": equipment, "database": database, **exclusion}
                                            for exclusion in exclusions)
            processing = list(scrap_processing_recipes(equipment, treatment, scrap_processes))
            treatment.extend(processing)
            processed_scrap[equipment].update(row["material_basis_products"] for row in processing)
            if not build or not treatment:
                raise ValueError(f"Empty build or retirement recipe for {equipment} in {database}")
            for table, rows in ((build_demands, build), (retirement_demands, treatment)):
                table.extend({"equipment": equipment, "database": database, **row} for row in rows)
            recipes[equipment, database] = treatment

    adjustments = [row for row in build_demands if row["role"] == "remove_embedded_emission"]
    adjusted_equipment = {row["equipment"] for row in adjustments}
    coverage = []
    for row in crosswalk:
        equipment = row["equipment"]
        rule = rules.get(equipment, {})
        positive = row["has_positive_additions"] == "True"
        status = "outside_projection"
        if positive:
            status = "lifetime_pending"
            if rule:
                status = "inventory_pending"
            if row["equipment"] in treatment_rules:
                status = rule.get("coverage", "partial")
        scope = " ".join(filter(None, (rule.get("scope", ""), *(
            scrap_rules[product]["scope"] for product in sorted(processed_scrap[equipment])
        ))))
        coverage.append({"group": row["group"], "stem_variable": row["stem_variable"],
                         "equipment": row["equipment"], "coverage": status,
                         "lifetime_years": rule.get("lifetime_years", "") if positive else "",
                         "lifetime_basis": rule.get("lifetime_basis", "") if positive else "",
                         "lifetime_source": rule.get("lifetime_source", "") if positive else "",
                         "construction_demands": "construction_demands.csv" if positive and row["equipment"] in treatment_rules else "",
                         "construction_biosphere_adjustments": "construction_biosphere_adjustments.csv" if positive and row["equipment"] in adjusted_equipment else "",
                         "operating_treatment_exclusions": "operating_treatment_exclusions.csv" if positive and rule.get("operating_treatment") else "",
                         "opening_stock_exclusions": "opening_stock_exclusions.csv" if positive and rule.get("opening_stock") else "",
                         "scope": scope if positive else "Zero or blank additions across SPS1–SPS4 in the 2025–2050 projection."})
    statuses = {row["stem_variable"]: row["coverage"] for row in coverage}
    stack_variables = {row["stem_variable"] for row in coverage if rules.get(row["equipment"], {}).get("stack_lifetime_hours")}
    stack_load = load_full_load_hours(stack_variables) if stack_variables else {}
    cohorts = []
    opening_stock = []
    stack_events = []
    scheduled_demands = []
    seen = set()

    def design_for(scenario, year):
        return max((record for record in databases if record["scenario"] == scenario and record["year"] <= year),
                   key=lambda record: record["year"])["database"]

    for annual in read_csv(RUN / "additions_dashboard/annual_additions.csv"):
        variable = annual["variable"].strip()
        if annual["phase"] != "projection" or variable not in indexed or not annual["annual_additions"]:
            continue
        quantity = float(annual["annual_additions"])
        if not isfinite(quantity) or quantity < 0:
            raise ValueError(f"Invalid annual additions for {variable}: {quantity}")
        if not quantity:
            continue
        year = int(annual["year"])
        scenario = annual["scenario"]
        key = scenario, variable, year
        if key in seen or not WINDOW[0] <= year <= WINDOW[1]:
            raise ValueError(f"Unexpected projection cohort {key}")
        seen.add(key)
        row = indexed[variable]
        equipment = row["equipment"]
        rule = rules.get(equipment, {})
        opening = rule.get("opening_stock", {})
        if int(annual["period_end"]) == opening.get("source_period_end"):
            if not isclose(float(annual["source_period_total"]), opening["source_period_total"], rel_tol=1e-12):
                raise ValueError(f"The reported opening-stock total changed for {key}")
            opening_stock.append({"scenario": scenario, "stem_variable": variable, "equipment": equipment,
                                  "installation_year": year, "annual_additions": quantity, "annual_unit": annual["annual_unit"],
                                  "source_period_end": annual["period_end"], "source_period_total": annual["source_period_total"],
                                  "evidence": opening["evidence"]})
            continue
        lifetime = rule.get("lifetime_years")
        if lifetime is not None and (type(lifetime) is not int or lifetime <= 0):
            raise ValueError(f"Expected a positive whole-year lifetime for {equipment}")
        design = design_for(scenario, year)
        retire_year = year + lifetime + 1 if lifetime else ""
        bundles = quantity * float(row["bundles_per_dashboard_unit"])
        stack_ages = []
        stack_hours = rule.get("stack_lifetime_hours", "")
        if stack_hours:
            stack_ages = list(stack_retirements(stack_load[scenario, variable], year, lifetime, stack_hours))
        first_stack = stack_ages[0] if stack_ages else {}
        cohorts.append({"scenario": scenario, "stem_variable": variable, "equipment": equipment,
                        "installation_year": year, "lifetime_years": lifetime or "", "retirement_year": retire_year,
                        "coverage": statuses[variable], "annual_additions": quantity, "annual_unit": annual["annual_unit"],
                        "construction_bundles": bundles, "design_database": design,
                        "first_stack_lifetime_years": first_stack.get("retirement_age", ""), "first_stack_design_life_hours": stack_hours,
                        "first_stack_accumulated_equivalent_hours": first_stack.get("plant_equivalent_hours_at_year_end", ""),
                        "first_stack_retirement_condition": first_stack.get("retirement_condition", ""),
                        "stationary_stack_count": len(stack_ages) if stack_ages else ""})
        plant_recipe = recipes.get((equipment, design), ())
        demands = [(demand, design, None) for demand in plant_recipe if not demand.get("stationary_stack_retirement")]
        for stack in stack_ages:
            stack_design = design_for(scenario, stack["fit_year"])
            stack_recipe = [demand for demand in recipes[equipment, stack_design] if demand.get("stationary_stack_retirement")]
            if not stack_recipe:
                raise ValueError(f"Missing stationary stack retirement treatment for {equipment} in {stack_design}")
            stack_events.append({"scenario": scenario, "stem_variable": variable, "equipment": equipment,
                                 "installation_year": year, **stack,
                                 "retirement_year": year + stack["retirement_age"] + 1,
                                 "construction_bundles": bundles, "design_database": stack_design})
            demands.extend((demand, stack_design, stack) for demand in stack_recipe)
        for demand, event_design, stack in demands:
            times = demand["replacement_lifetime_years"]
            component_age = demand["component_lifetime_years"]
            if stack:
                if times or component_age:
                    raise ValueError(f"Found competing stationary stack retirement dates for {equipment}")
                component_age = stack["retirement_age"]
            events = [(component_age, demand["retirement_demand_per_bundle"])]
            if times:
                ages = [int(age) for age in times.split(",")]
                if (not lifetime or ages != sorted(set(ages)) or not 0 < ages[0] <= ages[-1] < lifetime
                        or demand["component_lifetime_years"] in ages):
                    raise ValueError(f"Invalid replacement timing for {equipment}: {times}")
                encoded_weights = demand["replacement_weights"]
                weights = [float(weight) for weight in encoded_weights.split(",")] if encoded_weights else [1] * len(ages)
                amount = demand["deferred_replacement_treatment_per_bundle"] / fsum(weights)
                events.extend((age, amount * weight) for age, weight in zip(ages, weights, strict=True))
            for component_lifetime, amount in events:
                if not amount:
                    continue
                if component_lifetime != "" and (type(component_lifetime) is not int or component_lifetime <= 0):
                    raise ValueError(f"Invalid component lifetime for {equipment}: {component_lifetime}")
                scheduled_demands.append({
                    "scenario": scenario, "stem_variable": variable, "equipment": equipment, "coverage": statuses[variable],
                    "installation_year": year, "retirement_year": year + component_lifetime + 1 if component_lifetime else retire_year,
                    "component_lifetime_years": component_lifetime, "design_database": event_design,
                    "stationary_stack_number": stack["stack_number"] if stack else "",
                    **{key: demand[key] for key in ("name", "product", "location", "unit", "code", "inventory_role", "biosphere_database", "compartment")},
                    "physical_quantity": abs(amount) * bundles,
                    "demand": amount * bundles if demand["inventory_role"] == "treatment" else "",
                })
    expected = {row["stem_variable"] for row in crosswalk if row["has_positive_additions"] == "True"}
    if expected != {variable for _, variable, _ in seen}:
        raise ValueError("Crosswalk and annual projection have different active STEM variables")

    out = RUN / "end_of_life"
    out.mkdir(exist_ok=True)
    write_csv(out / "retirement_coverage.csv", coverage)
    write_csv(out / "construction_demands.csv", [row for row in build_demands if row["role"] != "remove_embedded_emission"])
    if adjustments:
        write_csv(out / "construction_biosphere_adjustments.csv", adjustments)
    if operation_exclusions:
        write_csv(out / "operating_treatment_exclusions.csv", operation_exclusions)
    write_csv(out / "retirement_recipes.csv", retirement_demands)
    write_csv(out / "retirement_cohorts.csv", cohorts)
    if opening_stock:
        write_csv(out / "opening_stock_exclusions.csv", opening_stock)
    if stack_events:
        write_csv(out / "stationary_stack_events.csv", stack_events)
    write_csv(out / "scheduled_retirement_demands.csv", scheduled_demands)
    print(f"Compiled {len(cohorts):,} cohorts and {len(scheduled_demands):,} scheduled inventory lines.")


if __name__ == "__main__":
    main()
