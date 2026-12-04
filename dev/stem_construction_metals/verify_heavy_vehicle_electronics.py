"""Check retired heavy-vehicle electronics against the fitted inventory."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import fsum, isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_retirement_schedule import cohort_key


MARKET = "market for used industrial electronic device"
WASTE = "used industrial electronic device"
INVERTER = "inverter, for electric passenger car"
LORRY_PDU = "power distribution unit, for electric passenger car"
BUS_PDU = "power distribution unit, bus, high voltage"
CONVERTER = "converter, heavy-duty vehicle, auxiliary DC,"
HYBRID = ("diesel_hybrid_bus_", "diesel_hybrid_coach_", "diesel_hybrid_lorry_")
ELECTRIC = ("passenger bus, battery electric", "passenger bus, fuel cell electric",
            "lorry production, battery electric", "lorry production, fuel cell electric")


def fitted_mass(node):
    """Count finished materials once and exclude services in kilogram units."""
    production, = node.production()
    assert production.input.key == node.key and production["amount"] == 1
    exchanges = list(node.technosphere())
    assert not any(exc["amount"] < 0 or exc.input["name"] == MARKET for exc in exchanges)
    return fsum(exc["amount"] for exc in exchanges
                if exc.input["unit"] == "kilogram" and not exc.input["reference product"].startswith("metal working"))


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {row["database"] for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]}
    masses = defaultdict(dict)
    for row in read_csv(folder / "construction_demands.csv"):
        equipment, database = row["equipment"], row["database"]
        if not equipment.startswith((*HYBRID, *ELECTRIC)) or row["role"] not in {
            "construction_component", "existing_first_build",
        }:
            continue
        node = bd.get_node(database=database, code=row["code"])
        quantity = float(row["demand_per_bundle"])
        supplies = [(node, quantity)] if row["role"] == "existing_first_build" else [
            (exc.input, quantity * exc["amount"]) for exc in node.technosphere()
        ]
        for provider, amount in supplies:
            product = provider["reference product"]
            assert provider["name"] != MARKET
            if product in (INVERTER, LORRY_PDU):
                assert provider["unit"] == "kilogram" and provider["location"] == "GLO"
                label, mass = ("inverter", amount) if product == INVERTER else ("distribution", amount)
                if product == LORRY_PDU:
                    assert amount == 4
            elif product == BUS_PDU or product.startswith(CONVERTER):
                assert provider["unit"] == "unit" and provider["location"] == "GLO"
                label = "distribution" if product == BUS_PDU else "converter"
                count, per_unit = (1, 11.149562) if product == BUS_PDU else (4, 4.5)
                assert amount == count and isclose(fitted_mass(provider), per_unit, rel_tol=1e-11)
                mass = amount * per_unit
            else:
                continue
            key = equipment, database
            assert label not in masses[key] and mass > 0
            masses[key][label] = mass

    equipment_set = {equipment for equipment, _ in masses}
    assert len(equipment_set) == 16
    assert masses.keys() == {(equipment, database) for equipment in equipment_set for database in databases}
    for (equipment, _), components in masses.items():
        assert "inverter" in components and "distribution" in components
        assert ("converter" in components) == equipment.startswith(ELECTRIC)

    recipes = defaultdict(list)
    residual_controls = defaultdict(list)
    body_providers = set()
    route_codes = {}
    for row in read_csv(folder / "retirement_recipes.csv"):
        key = row["equipment"], row["database"]
        if key not in masses:
            continue
        provider_key = row["database"], row["code"]
        if row["product"].startswith(("used bus", "used lorry")) and provider_key not in body_providers:
            body = bd.get_node(database=provider_key[0], code=provider_key[1])
            assert all(exc.input["reference product"] in {
                "waste emulsion paint", "waste glass", "waste mineral oil", "waste plastic, mixture",
                "zinc in car shredder residue",
            } for exc in body.technosphere())
            body_providers.add(provider_key)
        if row["name"] != MARKET:
            continue
        assert (row["location"], row["product"], row["unit"], row["inventory_role"]) == (
            "CH", WASTE, "kilogram", "treatment",
        )
        assert not row["component_lifetime_years"] and not row["replacement_lifetime_years"]
        assert float(row["removed_from_construction_per_bundle"]) == 0
        mass = -float(row["retirement_demand_per_bundle"])
        if row["material_basis_products"] == "battery auxiliary interface and power conditioning unit":
            residual_controls[key].append(mass)
        else:
            recipes[key].append(mass)
        assert route_codes.setdefault(key[1], row["code"]) == row["code"]

    assert recipes.keys() == masses.keys()
    for key, components in masses.items():
        assert len(recipes[key]) == len(components)
        assert all(isclose(a, b, rel_tol=1e-11) for a, b in zip(sorted(recipes[key]), sorted(components.values())))
    assert residual_controls == {key: [0.2] for key in masses if key[0].startswith("passenger bus, fuel cell electric")}
    assert route_codes.keys() == databases
    for database, code in route_codes.items():
        market = bd.get_node(database=database, code=code)
        production, = market.production()
        assert production.input.key == market.key and production["amount"] == -1
        treatment, = [exc for exc in market.technosphere() if exc.input["reference product"] == WASTE]
        assert treatment["amount"] == -1 and treatment.input["location"] == "CH"
        assert treatment.input["name"] == "treatment of used industrial electronic device, manual dismantling"

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv")
               if row["equipment"] in equipment_set}
    observed = defaultdict(list)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] not in equipment_set or row["name"] != MARKET:
                continue
            key = cohort_key(row)
            event = cohorts[key]
            assert row["design_database"] == event["design_database"]
            assert row["retirement_year"] == event["retirement_year"]
            assert not row["component_lifetime_years"] and row["inventory_role"] == "treatment"
            quantity = float(row["physical_quantity"])
            assert quantity > 0 and quantity == -float(row["demand"])
            observed[key].append(quantity)
    assert observed.keys() == cohorts.keys()
    totals = defaultdict(Counter)
    for key, row in cohorts.items():
        design = row["equipment"], row["design_database"]
        bundles = float(row["construction_bundles"])
        expected = sorted(mass * bundles for mass in [*masses[design].values(), *residual_controls[design]])
        assert len(expected) == len(observed[key])
        assert all(isclose(a, b, rel_tol=1e-11) for a, b in zip(expected, sorted(observed[key])))
        totals[key[0]].update({component: mass * bundles for component, mass in masses[design].items()})

    inverter_masses = [components["inverter"] for components in masses.values()]
    report = {
        "design_databases": len(databases),
        "treatment": {"activity": MARKET, "reference_product": WASTE, "location": "CH", "unit": "kilogram"},
        "vehicle_designs": len(equipment_set),
        "body_treatment_providers_checked": len(body_providers),
        "installation_cohorts": len(cohorts),
        "cohorts_with_retirement_after_2050": sum(int(row["retirement_year"]) > 2050 for row in cohorts.values()),
        "electronics_lines_verified": sum(len(masses[row["equipment"], row["design_database"]]) for row in cohorts.values()),
        "inverter_kg_per_vehicle_range": [min(inverter_masses), max(inverter_masses)],
        "bus_distribution_kg": 11.149562,
        "lorry_distribution_kg": 4,
        "converter_kg_per_equipped_vehicle": 18,
        "retired_device_kg_by_scenario": totals,
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "heavy_vehicle_electronics_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
