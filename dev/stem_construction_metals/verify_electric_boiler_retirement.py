"""Reconcile boiler retirement mass, treatment and timing with the source profiles."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import fsum, isclose

import bw2data as bd
import yaml

from audit_end_of_life import read_csv
from map_construction import HERE, RUN, WINDOW
from verify_retirement_schedule import cohort_key, reconciled


PROFILES = {
    "electric_space": "residential_space", "electric_services": "services",
    "electric_industry": "industry", "electric_water": "residential_water",
}
STEEL = "Separated boiler steel for scrap sorting"
STEEL_SORTING = "treatment of waste bulk iron, excluding reinforcement, sorting plant"
BRASS = "Separated boiler brass for scrap sorting"
CONTROL = "market for electronics scrap from control units"
RUBBER = "treatment of waste rubber, unspecified, municipal incineration FAE"
FREIGHT = "market for transport, freight, lorry, 16-32 metric ton, diesel, EURO 6"
RAIL_FREIGHT = "market for transport, freight, train"
WATER_INSULATION = "Separated water heater insulation for specialist sorting"


def expected_quantities(profile, material_names):
    """Read the original equipment composition and apply the documented treatment split."""
    if "materials_kg" in profile:
        masses = profile["materials_kg"]
        routes = {
            STEEL: 20.43, BRASS: 0.68, CONTROL: 0.52, WATER_INSULATION: 0.13,
            "waste paperboard, unsorted, Recycled Content cut-off": 0.13,
            "treatment of waste plastic, mixture, municipal incineration FAE": 4.69,
            "treatment of waste bitumen sheet, municipal incineration FAE": 0.01,
            "treatment of waste polyurethane, municipal incineration FAE": 4.42,
        }
        assert isclose(fsum(routes.values()), fsum(masses.values()))
        routes[FREIGHT] = 3.31807
    else:
        masses = {material: profile["mass_kg"] * share for material, share in profile["material_fractions"].items()
                  if material != "unmodelled"}
        steel = masses["stainless" if "stainless" in masses else "low_alloy"]
        routes = {STEEL: steel, BRASS: masses["brass"], CONTROL: masses["electronics"], RUBBER: masses["rubber"]}
        # Hischier et al. (2005), Table 2, gives the Swiss collection distance and mode split.
        collection_tkm = profile["mass_kg"] * 42.75 / 1000
        routes[FREIGHT] = collection_tkm * 0.66
        routes[RAIL_FREIGHT] = collection_tkm * 0.34
    assert isclose(profile["mass_kg"], fsum(masses.values()) +
                   profile["mass_kg"] * profile.get("material_fractions", {}).get("unmodelled", 0))
    routes[STEEL_SORTING] = routes[STEEL]
    return routes, {material_names[material]: mass for material, mass in masses.items()}


def main():
    folder = RUN / "end_of_life"
    config = yaml.safe_load((HERE.parents[1] / "configuration_file/electric_boiler_equipment.yaml").read_text())
    profiles = {equipment: config["profiles"][profile] for equipment, profile in PROFILES.items()}
    expected = {equipment: expected_quantities(profile, config["materials"]) for equipment, profile in profiles.items()}
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {row["database"] for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]}
    design_keys = {(equipment, database) for equipment in profiles for database in databases}
    verified_designs = set()
    for row in read_csv(folder / "construction_demands.csv"):
        equipment, database = row["equipment"], row["database"]
        if equipment not in profiles:
            continue
        assert row["role"] == "construction_component" and float(row["demand_per_bundle"]) == 1
        key = equipment, database
        assert key not in verified_designs
        verified_designs.add(key)
        node = bd.get_node(database=database, code=row["code"])
        assert node["name"] == f"electric boiler equipment production, {profiles[equipment]['model']}"
        exchanges = list(node.technosphere())
        assert all(exchange.input["unit"] == "kilogram" and exchange["amount"] > 0 for exchange in exchanges)
        quantities = {exchange.input["name"]: exchange["amount"] for exchange in exchanges}
        assert len(quantities) == len(exchanges) and reconciled(quantities, expected[equipment][1])
    assert verified_designs == design_keys

    recipes = defaultdict(dict)
    for row in read_csv(folder / "retirement_recipes.csv"):
        equipment, database = row["equipment"], row["database"]
        if equipment not in profiles:
            continue
        name = row["name"]
        assert name not in recipes[equipment, database]
        assert not row["component_lifetime_years"] and not row["replacement_lifetime_years"]
        assert float(row["removed_from_construction_per_bundle"]) == 0
        amount = float(row["retirement_demand_per_bundle"])
        is_freight = name in (FREIGHT, RAIL_FREIGHT)
        assert (row["unit"], amount > 0) == (("ton kilometer", True) if is_freight else ("kilogram", False))
        if is_freight:
            assert row["inventory_role"] == "treatment" and row["code"]
            assert row["location"] == ("RER" if name == FREIGHT else "NEU")
        if name in (STEEL, BRASS, WATER_INSULATION):
            assert row["inventory_role"] == "material_handoff" and row["location"] == "CH" and not row["code"]
        if name == STEEL_SORTING:
            assert row["inventory_role"] == "treatment" and row["location"] == "CH"
            provider = bd.get_node(database=database, code=row["code"])
            assert all(exchange.input["unit"] != "ton kilometer" for exchange in provider.technosphere())
        recipes[equipment, database][name] = abs(amount)
    assert recipes.keys() == design_keys
    assert all(reconciled(routes, expected[equipment][0]) for (equipment, _), routes in recipes.items())

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] in profiles}
    events = defaultdict(dict)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] not in profiles:
                continue
            key = cohort_key(row)
            event = cohorts[key]
            event_year = key[2] + profiles[row["equipment"]]["lifetime_years"] + 1
            assert row["design_database"] == event["design_database"]
            assert int(row["retirement_year"]) == int(event["retirement_year"]) == event_year
            assert row["name"] not in events[key]
            if row["name"] in (STEEL, BRASS, WATER_INSULATION):
                assert not row["demand"]
            if row["name"] in (FREIGHT, RAIL_FREIGHT, STEEL_SORTING):
                sign = -1 if row["name"] == STEEL_SORTING else 1
                assert float(row["demand"]) == sign * float(row["physical_quantity"])
            events[key][row["name"]] = float(row["physical_quantity"])
    assert events.keys() == cohorts.keys()
    assert all(reconciled(events[key], {name: mass * float(row["construction_bundles"])
                                       for name, mass in expected[row["equipment"]][0].items()})
               for key, row in cohorts.items())

    report = {
        "design_databases": len(databases), "equipment_recipes": len(verified_designs),
        "cohorts": len(cohorts), "cohorts_by_equipment": Counter(row["equipment"] for row in cohorts.values()),
        "cohorts_retiring_after_2050": sum(int(row["retirement_year"]) > 2050 for row in cohorts.values()),
        "events": sum(map(len, events.values())),
        "modelled_product_kg_per_unit": {equipment: fsum(masses.values()) for equipment, (_, masses) in expected.items()},
        "unidentified_kg_per_unit": {
            equipment: profile["mass_kg"] * profile.get("material_fractions", {}).get("unmodelled", 0)
            for equipment, profile in profiles.items()
        },
        "water_heater_transport_tkm_per_unit": expected["electric_water"][0][FREIGHT],
        "transport_tkm_per_unit": {
            equipment: {name: routes[name] for name in (FREIGHT, RAIL_FREIGHT) if name in routes}
            for equipment, (routes, _) in expected.items()
        },
        "steel_gate_sorting_kg_per_unit": {
            equipment: routes[STEEL_SORTING] for equipment, (routes, _) in expected.items()
        },
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "electric_boiler_retirement_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
