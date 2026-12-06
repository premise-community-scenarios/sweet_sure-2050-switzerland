"""Verify whole-life tyre treatment in the 22 mapped heavy-vehicle recipes."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import fsum, isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_retirement_schedule import cohort_key, reconciled


KILN = ("clinker production", "CH", "used tyre", "kilogram")
WHEEL_ASSEMBLY = "tires and wheels, for lorry"
TYRE_MATERIALS = {"acrylonitrile", "synthetic rubber"}
# Aliapur Table 7 collection distances and Maga et al. Table 5 grinding inputs.
GROUND_TYRE_KG = 966
COLLECTION_KM = (142_000 * 77 + 127_000 * 74) / (142_000 + 127_000)
LONG_LORRY = "transport, freight, lorry, >32 metric ton, diesel, EURO 6"
PREPARATION = {
    ("market for transport, freight, lorry", "NEU", "transport, freight, lorry", "ton kilometer"):
        COLLECTION_KM / GROUND_TYRE_KG,
    (f"market for {LONG_LORRY}", "RER", LONG_LORRY, "ton kilometer"): 50 / 1000,
    ("market for electricity, medium voltage (SPS)", "CH", "electricity, medium voltage", "kilowatt hour"):
        47.2 / GROUND_TYRE_KG,
    ("market for tap water", "CH", "tap water", "kilogram"): 150 / GROUND_TYRE_KG,
    ("market for steel, low-alloyed, hot rolled", "GLO", "steel, low-alloyed, hot rolled", "kilogram"):
        0.23 / GROUND_TYRE_KG,
    ("market for heavy fuel oil", "CH", "heavy fuel oil", "kilogram"): 0.011 / GROUND_TYRE_KG,
}
KILN_EMISSIONS = {
    ("Carbon dioxide, fossil", "", "", "kilogram"): 26.4 * 84 / 1000 * 0.73,
    ("Carbon dioxide, non-fossil", "", "", "kilogram"): 26.4 * 84 / 1000 * 0.27,
    ("Dinitrogen monoxide", "", "", "kilogram"): 26.4e-6 * 4,
}
RATES = {KILN: -1, **PREPARATION, **KILN_EMISSIONS}


def selector(row):
    return row["name"], row["location"], row["product"], row["unit"]


def tyre_set_mass(equipment, database, components, custom_build):
    """Trace the installed nonmetal mass to the current CLIC supplier."""
    if equipment in components:
        row = components[equipment]
        root = bd.get_node(database=database, name=row["dataset"], location=row["location"], product=row["reference_product"])
        wheel, = [e for e in root.technosphere() if e.input["name"] == WHEEL_ASSEMBLY]
        assembly = wheel.input
        amount = wheel["amount"] * float(row["quantity_per_bundle"])
    else:
        row = custom_build[equipment, database]
        assembly = bd.get_node(database=database, code=row["input_code"])
        amount = float(row["initial_amount_per_bundle"])
    assert assembly["name"] == WHEEL_ASSEMBLY and assembly["unit"] == "kilogram"
    materials = {e.input["reference product"]: e["amount"] for e in assembly.technosphere()
                 if e.input["reference product"] in TYRE_MATERIALS and e.input["unit"] == "kilogram"}
    assert materials.keys() == TYRE_MATERIALS and all(value > 0 for value in materials.values())
    return amount * fsum(materials.values())


def tyre_interval(group):
    """Round the EU service mileages by the CLIC annual distance proxies."""
    km_per_set, km_per_year = {
        "urban buses": (150_000, 50_000), "coaches": (150_000, 50_000),
        "light duty vehicles": (40_000, 22_660), "heavy duty vehicles": (150_000, 73_000),
    }[group]
    return round(km_per_set / km_per_year)


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}

    coverage = read_csv(folder / "retirement_coverage.csv")
    dimensions = {r["equipment"]: (r["group"], int(r["lifetime_years"])) for r in coverage if r["coverage"] == "partial"}
    mapping = RUN / "construction_mapping"
    components = {r["equipment"]: r for r in read_csv(mapping / "construction_components.csv")}
    custom_build = {(r["equipment"], r["database"]): r for r in read_csv(mapping / "initial_build_demands.csv")
                    if r["input_activity"] == WHEEL_ASSEMBLY}
    recipes = defaultdict(dict)
    codes = {}
    body_treatment = {}
    for row in read_csv(folder / "retirement_recipes.csv"):
        if selector(row) in RATES and set(row["material_basis_products"].split("; ")) == TYRE_MATERIALS:
            key = row["equipment"], row["database"]
            service = selector(row)
            assert service not in recipes[key]
            assert row["source"] == "material_input_proxy"
            assert row["inventory_role"] == ("direct_emission" if service in KILN_EMISSIONS else "treatment")
            assert not float(row["removed_from_construction_per_bundle"])
            recipes[key][service] = row
            provider_db = row["biosphere_database"] or key[1]
            assert codes.setdefault((provider_db, service), row["code"]) == row["code"]
        elif row["product"].startswith(("used bus", "used lorry")):
            body_treatment[row["equipment"], row["database"]] = row["code"]

    equipment_names = {equipment for equipment, _ in recipes}
    assert len(equipment_names) == 22
    assert recipes.keys() == {(equipment, database) for equipment in equipment_names for database in databases}
    event_mass = {}
    for (equipment, database), services in recipes.items():
        assert services.keys() == RATES.keys()
        group, lifetime = dimensions[equipment]
        interval = tyre_interval(group)
        ages = list(range(interval, lifetime, interval)) + [lifetime]
        years_in_use = [end - start for start, end in zip([0, *ages[:-1]], ages, strict=True)]
        mass = tyre_set_mass(equipment, database, components, custom_build)
        worn = {age: mass * (1 - 0.15 * use / interval) for age, use in zip(ages, years_in_use, strict=True)}
        event_mass[equipment, database] = worn
        for service, row in services.items():
            assert isclose(float(row["material_basis_quantity_per_bundle"]), mass, rel_tol=1e-11)
            assert int(row["component_lifetime_years"]) == lifetime
            assert row["replacement_lifetime_years"] == ",".join(map(str, ages[:-1]))
            assert isclose(float(row["retirement_demand_per_bundle"]), worn[lifetime] * RATES[service], rel_tol=1e-11)
            assert isclose(float(row["deferred_replacement_treatment_per_bundle"]),
                           fsum(worn[age] for age in ages[:-1]) * RATES[service], rel_tol=1e-11)

    # The historical v2 bus disposal included a tyre freight exchange. Check the linked v3.12 inventories.
    body_providers = {(database, body_treatment[equipment, database]) for equipment, database in recipes}
    for database, code in body_providers:
        body = bd.get_node(database=database, code=code)
        assert body["location"] == "CH"
        for exchange in body.technosphere():
            product = exchange.input["reference product"]
            assert not product.startswith("transport, freight") and product not in ("used tyre", "waste rubber, unspecified")

    maintenance = ("maintenance, bus", "maintenance, lorry 16 metric ton", "maintenance, lorry 28 metric ton")
    for database in databases:
        for product in maintenance:
            provider = bd.get_node(database=database, name=product, location="CH", product=product)
            # Existing rubber purchases do not constitute tyre treatment.
            waste_products = {e.input["reference product"] for e in provider.technosphere() if e["amount"] < 0}
            assert waste_products.isdisjoint({"used tyre", "waste rubber, unspecified", "waste, pneumatic tyres"})

    assert all((database, service) in codes for database in databases for service in (KILN, *PREPARATION))
    for (database, service), code in codes.items():
        node = bd.get_node(database=database, code=code)
        if service in KILN_EMISSIONS:
            assert node["name"] == service[0] and node["unit"] == service[3]
            assert node["categories"] == ("air", "non-urban air or from high stacks")
            continue
        assert (node["name"], node["location"], node["reference product"], node["unit"]) == service
        production, = node.production()
        assert production.input.key == node.key and production["amount"] == (-1 if service == KILN else 1)
        if service == KILN:
            assert not list(node.technosphere()) and not list(node.biosphere())

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv")
               if (row["equipment"], row["design_database"]) in event_mass}
    worn = {(key, age): quantity * float(row["construction_bundles"])
            for key, row in cohorts.items()
            for age, quantity in event_mass[row["equipment"], row["design_database"]].items()}
    scheduled = defaultdict(dict)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            key = cohort_key(row)
            service = selector(row)
            if service not in RATES or not row["component_lifetime_years"]:
                continue
            age = int(row["component_lifetime_years"])
            event = key, age
            if event not in worn:
                continue
            emission = service in KILN_EMISSIONS
            amount = float(row["physical_quantity"] if emission else row["demand"])
            # A vessel replacement can use the same freight supplier in the same year.
            if not isclose(amount, worn[event] * RATES[service], rel_tol=1e-11):
                continue
            cohort = cohorts[key]
            database = cohort["design_database"]
            provider_db = row["biosphere_database"] if emission else database
            assert row["design_database"] == database and row["code"] == codes[provider_db, service]
            assert row["inventory_role"] == ("direct_emission" if emission else "treatment") and service not in scheduled[event]
            assert int(row["retirement_year"]) == key[2] + age + 1 <= int(cohort["retirement_year"])
            assert isclose(float(row["physical_quantity"]), abs(amount))
            if emission:
                assert not row["demand"] and row["compartment"] == "air / non-urban air or from high stacks"
            scheduled[event][service] = amount
    assert scheduled.keys() == worn.keys()
    for event, quantity in worn.items():
        assert reconciled(scheduled[event], {service: quantity * rate for service, rate in RATES.items()})

    events_per_cohort = Counter(key for key, _ in scheduled)

    report = {
        "scope": "Collection, grinding and kiln treatment for the full sequence of tyres. Fit replacements at the same interval and mass as the original set. Use linear wear for the final set. Recovery carries zero credit.",
        "design_databases_checked": len(databases),
        "body_treatment_providers_checked_for_direct_overlap": len(body_providers),
        "maintenance_providers_checked_for_direct_overlap": len(databases) * len(maintenance),
        "cohorts_checked": len(cohorts),
        "tyre_set_events_checked": len(scheduled),
        "tyre_set_events_after_2050": sum(key[2] + age + 1 > 2050 for key, age in scheduled),
        "cohorts_by_number_of_tyre_sets": dict(sorted(Counter(events_per_cohort.values()).items())),
        "treatment_demands_checked": len(scheduled) * (len(PREPARATION) + 1),
        "direct_emissions_checked": len(scheduled) * len(KILN_EMISSIONS),
        "collection_distance_km_proxy": COLLECTION_KM,
        "grinder_to_kiln_distance_km_proxy": 50,
        "worn_tyre_mass_kg_by_scenario": {scenario: fsum(value for (key, _), value in worn.items() if key[0] == scenario)
                                         for scenario in sorted({key[0] for key in cohorts})},
        "services": [{"name": name, "location": location, "product": product, "unit": unit,
                      "per_kg_worn_tyre": rate, "total": fsum(rows[name, location, product, unit] for rows in scheduled.values())}
                     for (name, location, product, unit), rate in PREPARATION.items()],
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "road_tyre_preparation_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
