"""Reconcile PtL media replacement and treatment with both first-build inventories."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from hashlib import sha256
from math import fsum, isclose

import bw2data as bd

from audit_end_of_life import read_csv
from build_ptl_diesel import route
from map_construction import RUN, WINDOW
from verify_retirement_schedule import cohort_key, reconciled


DIESEL = "ptl_diesel"
GASOLINE = "ptl_gasoline"
RWGS = "spent RWGS catalyst and sorbent mixture"
METHANOL = "spent methanol synthesis catalyst"
MTG = "spent MTG zeolite catalyst"
ROAD = "transport, freight, lorry"
RAIL = "transport, freight, train"
ACID = "sulfuric acid"
WATER = "water, deionised"
METHANOL_OXIDES = {"copper oxide", "zinc oxide", "aluminium oxide, metallurgical"}
SOURCE_NODES = {
    ACID: ("market for sulfuric acid", "RER", "kilogram"),
    WATER: ("market for water, deionised", "CH", "kilogram"),
}


def gasoline_first_charges():
    with (RUN / "ptl_gasoline/source_ledger.tsv").open(newline="", encoding="utf-8") as stream:
        amounts = {row["product"]: float(row["amount"]) * float(row["factor"])
                   for row in DictReader(stream, delimiter="\t") if row["stage"] == "First charge" and row["unit"] == "kilogram"}
    assert amounts.keys() == METHANOL_OXIDES | {"zeolite, powder"}
    return amounts


def gasoline_boundary(database):
    """Check the linked conversion and synthesis routes for existing media disposal."""
    gasoline = bd.get_node(database=database, location="EUR", product="gasoline, synthetic",
                           name="gasoline production, from methanol, hydrogen from electrolysis, CO2 from DAC, energy allocation")
    distillation, = [e.input for e in gasoline.technosphere() if e.input["reference product"] == "methanol, purified"]
    synthesis, = [e.input for e in distillation.technosphere() if e.input["reference product"] == "methanol, unpurified"]
    facilities = {e.input for node in (distillation, synthesis) for e in node.technosphere()
                  if e.input["reference product"] == "methanol production facility, construction"}
    assert facilities
    for node in (gasoline, distillation, synthesis, *facilities):
        assert node.key[0] == database
        wastes = {e.input["reference product"] for e in node.technosphere() if e["amount"] < 0}
        assert all("catalyst" not in p and "zeolite" not in p and "sorbent" not in p for p in wastes)
    water, = [e["amount"] for e in synthesis.technosphere() if e.input["reference product"] == "tap water"]
    wastewater, = [e["amount"] for e in synthesis.technosphere() if e.input["reference product"] == "wastewater, average"]
    assert water > 0 and isclose(water, -wastewater * 1000, rel_tol=1e-11)


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}
    build = defaultdict(dict)
    for row in read_csv(folder / "construction_demands.csv"):
        equipment, product = row["equipment"], row["product"]
        if equipment in (DIESEL, GASOLINE) and product in METHANOL_OXIDES | {"RWGS catalyst", "zeolite, powder"}:
            key = equipment, row["database"]
            assert row["role"] == "existing_first_build" and row["unit"] == "kilogram" and product not in build[key]
            build[key][product] = float(row["demand_per_bundle"])

    # Size the paired reactor and diesel allocation independently from supporting Tables S3 and S18.
    diesel_share = 286404 / fsum((190189, 143100, 286404, 164908))
    pairs = 40967000 / 24 * 0.875 / 5800
    expected_diesel = {"RWGS catalyst": pairs * diesel_share * 880, "zeolite, powder": pairs * diesel_share * 3560}
    expected_gasoline = gasoline_first_charges()
    masses = {
        RWGS: fsum(expected_diesel.values()),
        METHANOL: fsum(expected_gasoline[p] for p in METHANOL_OXIDES),
        MTG: expected_gasoline["zeolite, powder"],
    }
    acid = 22.1 * 2.16 * 0.098079  # kg pure acid per kg catalyst from the experimental solution charge
    water = 22.1 * 1.130 - acid

    suppliers = {}
    by_equipment = {}
    for database in databases:
        assert reconciled(build[DIESEL, database], expected_diesel)
        assert reconciled(build[GASOLINE, database], expected_gasoline)
        _, reactor, _ = route(database)
        reactor_exchanges = list(reactor.technosphere())
        original = {exc.input["reference product"]: exc["amount"] for exc in reactor_exchanges if exc["amount"] > 0}
        assert original["RWGS catalyst"] == 6600 and original["zeolite, powder"] == 26700
        waste = {exc.input["reference product"] for exc in reactor_exchanges if exc["amount"] < 0}
        assert all("zeolite" not in product and "catalyst" not in product for product in waste)
        gasoline_boundary(database)

        origins = bd.get_node(database=database, name="market for hazardous waste, for incineration", location="CH",
                              product="hazardous waste, for incineration")
        freight = {}
        for exchange in origins.technosphere():
            provider, amount = exchange.input, exchange["amount"]
            product = provider["reference product"]
            if product in (ROAD, RAIL):
                assert provider.key[0] == database and provider["location"] == "NEU" and provider["unit"] == "ton kilometer"
                assert provider["name"] == f"market for {product}" and amount > 0
                suppliers[database, product] = provider.key[1]
                freight[product] = amount
        assert freight.keys() == {ROAD, RAIL}
        for product, (name, location, unit) in SOURCE_NODES.items():
            provider = bd.get_node(database=database, name=name, location=location, product=product)
            assert provider["unit"] == unit
            suppliers[database, product] = provider.key[1]
        by_equipment[database] = {
            DIESEL: {RWGS: (4, freight)},
            GASOLINE: {METHANOL: (4, {**freight, ACID: acid, WATER: water}), MTG: (1, freight)},
        }

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv")
               if row["equipment"] in (DIESEL, GASOLINE)}
    expected = defaultdict(list)
    handoff_events = Counter()
    for key, cohort in cohorts.items():
        database = cohort["design_database"]
        assert int(cohort["lifetime_years"]) == 20
        scale = float(cohort["construction_bundles"])
        for material, (interval, services) in by_equipment[database][cohort["equipment"]].items():
            for age in range(interval, 21, interval):
                mass = masses[material] * scale
                expected[key, age, material].append(mass)
                handoff_events[material] += 1
                for product, rate in services.items():
                    expected[key, age, product].append(mass * rate)

    observed = defaultdict(list)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] not in (DIESEL, GASOLINE) or not row["component_lifetime_years"]:
                continue
            key = cohort_key(row)
            age, product = int(row["component_lifetime_years"]), row["product"]
            assert (key, age, product) in expected
            database = cohorts[key]["design_database"]
            assert row["design_database"] == database and int(row["retirement_year"]) == key[2] + age + 1
            mass = float(row["physical_quantity"])
            if product in masses:
                assert row["inventory_role"] == "material_handoff" and not row["demand"] and not row["code"]
                assert row["location"] == "CH" and row["unit"] == "kilogram"
            else:
                assert row["inventory_role"] == "treatment" and row["code"] == suppliers[database, product]
                assert isclose(mass, float(row["demand"]), rel_tol=1e-12) and mass > 0
            observed[key, age, product].append(mass)
    assert observed.keys() == expected.keys()
    for key, amounts in expected.items():
        assert all(isclose(old, new, rel_tol=1e-11)
                   for old, new in zip(sorted(observed[key]), sorted(amounts), strict=True))

    report = {
        "design_databases_checked": len(databases),
        "legacy_diesel_and_gasoline_routes_checked_for_media_disposal": 2 * len(databases),
        "cohorts_checked_by_equipment": Counter(row["equipment"] for row in cohorts.values()),
        "dry_charge_mass_proxy_kg_per_allocated_bundle": masses,
        "handoff_events_verified": handoff_events,
        "handoff_events_after_2050": sum(key[2] + age + 1 > 2050 for key, age, product in observed if product in masses),
        "treatment_and_handoff_lines_verified": sum(map(len, observed.values())),
        "initial_leach_kg_per_kg_dry_methanol_catalyst": {ACID: acid, WATER: water},
        "archived_sources": {name: sha256((folder / "sources" / name).read_bytes()).hexdigest()
                             for name in ("van_der_giesen_rwgs_supplement.pdf", "nrel_47594_mtg.pdf")},
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "ptl_media_retirement_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
