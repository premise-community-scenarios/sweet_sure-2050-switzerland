"""Reconcile the two fuel designs' spent charges against their original construction inputs."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import fsum, isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_gasifier_retirement import CARBONATE, ELECTRICITY, collection, dry_zinc_treatment_rates, ledger, purchased
from verify_retirement_schedule import cohort_key, reconciled


POPLAR = "poplar_ft_diesel"
METHANATION = "methanation"
ROAD = "transport, freight, lorry"
RAIL = "transport, freight, train"
WATER = "water, deionised"
CAUSTIC = "sodium hydroxide, without water, in 50% solution state"
HEAT = "heat, district or industrial, natural gas"
SODA_ASH = "soda ash, light"
ACID = "sulfuric acid"
SUPPLIERS = {
    WATER: ("market for water, deionised", "CH", "kilogram"),
    CAUSTIC: (f"market for {CAUSTIC}", "RER", "kilogram"),
    HEAT: ("heat production, natural gas, at industrial furnace >100kW", "Europe without Switzerland", "megajoule"),
    ELECTRICITY: ("market for electricity, medium voltage", "CH", "kilowatt hour"),
    CARBONATE: ("market for calcium carbonate, precipitated", "RER", "kilogram"),
    SODA_ASH: ("market for soda ash, light", "RER", "kilogram"),
    ACID: ("market for sulfuric acid", "RER", "kilogram"),
}


def first_charges(inventory_folder, stage, labels):
    by_label = defaultdict(list)
    by_product = defaultdict(list)
    with (RUN / inventory_folder / "source_ledger.tsv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream, delimiter="\t"):
            if row["stage"] != stage:
                continue
            assert row["unit"] == row["target_unit"] == "kilogram"
            amount = float(row["amount"]) * float(row["factor"])
            assert amount > 0
            by_label[row["label"]].append(amount)
            by_product[row["product"]].append(amount)
    assert by_label.keys() == set().union(*labels.values())
    masses = {product: fsum(quantity for label in members for quantity in by_label[label])
              for product, members in labels.items()}
    return masses, {product: fsum(amounts) for product, amounts in by_product.items()}


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}
    zinc = "spent zinc oxide sorbent, dry charge basis"
    reformer = "spent nickel-alumina reforming catalyst"
    ft = "spent cobalt-alumina Fischer–Tropsch catalyst"
    hydrocracker = "spent nickel-molybdenum wax hydrocracking catalyst"
    coating = "spent nickel-alumina honeycomb coating"
    pellets = "spent nickel-alumina methanation pellets"
    poplar_masses, poplar_purchases = first_charges(POPLAR, "Initial media", {
        zinc: ("First zinc oxide charge",),
        reformer: ("Nickel in first autothermal reformer charge", "Alumina in first autothermal reformer charge"),
        ft: ("Cobalt in first FT catalyst charge", "Alumina in first FT catalyst charge"),
        hydrocracker: ("First wax hydrocracking catalyst charge",),
    })
    methane_masses, methane_purchases = first_charges("falkenhagen_methanation", "Initial catalyst", {
        coating: ("Initial honeycomb catalyst coating",), pellets: ("Initial polishing catalyst pellets",),
    })
    masses = poplar_masses | methane_masses
    reformer_acid = 5 * 5.5 * 0.098079
    ft_caustic = 1260 / 420 * 0.25
    pellet_caustic = 5 * 1.06 * 0.040
    treatment = {
        POPLAR: {
            zinc: (2, True, dry_zinc_treatment_rates()),
            reformer: (3, True, {ACID: reformer_acid, WATER: 5 * 1.312 - reformer_acid}),
            ft: (3, True, {CAUSTIC: ft_caustic, WATER: 1260 / 420 - 2 * ft_caustic}),
            hydrocracker: (3, True, {SODA_ASH: 0.3, ELECTRICITY: 3000 / 907.18474,
                                    HEAT: 12 * 1055.05585262 / 907.18474 * 0.8 * 0.9}),
        },
        METHANATION: {coating: (0, False, {}), pellets: (2, True, {CAUSTIC: pellet_caustic,
                                                                 WATER: 5 * 1.043 - 2 * pellet_caustic})},
    }
    purchases = {POPLAR: poplar_purchases, METHANATION: methane_purchases}
    build = defaultdict(lambda: defaultdict(float))
    for row in read_csv(folder / "construction_demands.csv"):
        equipment, product = row["equipment"], row["product"]
        if equipment in purchases and product in purchases[equipment]:
            assert row["role"] == "existing_first_build" and row["unit"] == "kilogram"
            build[equipment, row["database"]][product] += float(row["demand_per_bundle"])

    freight, providers, liner_freight = {}, {}, {}
    for database in databases:
        for equipment, amounts in purchases.items():
            assert reconciled(build[equipment, database], amounts)
        waste = bd.get_node(database=database, name="market for hazardous waste, for incineration",
                            location="CH", product="hazardous waste, for incineration")
        freight[database] = {}
        for exchange in waste.technosphere():
            supplier = exchange.input
            product = supplier["reference product"]
            if product in (ROAD, RAIL):
                assert supplier.key[0] == database and supplier["unit"] == "ton kilometer"
                assert supplier["name"] == f"market for {product}" and supplier["location"] == "NEU"
                assert product not in freight[database] and exchange["amount"] > 0
                freight[database][product] = exchange["amount"]
                providers[database, product] = supplier.key[1], supplier["unit"]
        assert freight[database].keys() == {ROAD, RAIL}
        for product, (name, location, unit) in SUPPLIERS.items():
            supplier = bd.get_node(database=database, name=name, location=location, product=product)
            assert supplier["unit"] == unit
            providers[database, product] = supplier.key[1], unit
        liner_freight[database] = collection(database, "market for waste brick", "waste brick")

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] in treatment}
    expected, observed = defaultdict(list), defaultdict(list)
    events, after_2050 = Counter(), Counter()
    for key, cohort in cohorts.items():
        database, equipment = cohort["design_database"], cohort["equipment"]
        life = int(cohort["lifetime_years"])
        assert life == {POPLAR: 25, METHANATION: 20}[equipment]
        for product, (interval, use_freight, coefficients) in treatment[equipment].items():
            ages = [*range(interval, life, interval), life] if interval else [life]
            quantity = masses[product] * float(cohort["construction_bundles"])
            for age in ages:
                expected[key, age, product].append(quantity)
                events[product] += 1
                after_2050[product] += key[2] + age + 1 > WINDOW[1]
                services = coefficients | (freight[database] if use_freight else {})
                for service, factor in services.items():
                    expected[key, age, service].append(quantity * factor)

    lines = 0
    liner_kg = purchased(ledger(POPLAR)["Gasifier refractory lining"])
    liner_lines = set()
    media_products = {*masses, ROAD, RAIL, *SUPPLIERS}
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            product = row["product"]
            if row["equipment"] not in treatment or product not in media_products:
                continue
            key = cohort_key(row)
            year = int(row["retirement_year"])
            age = year - key[2] - 1
            database = row["design_database"]
            assert database == cohorts[key]["design_database"]
            quantity = float(row["physical_quantity"])
            if row["equipment"] == POPLAR and product in (ROAD, RAIL) and age in (10, 20, 25):
                liner_provider, rate = liner_freight[database][product]
                liner_quantity = liner_kg * rate * float(cohorts[key]["construction_bundles"])
                if row["code"] == liner_provider and isclose(quantity, liner_quantity, rel_tol=1e-11, abs_tol=0):
                    assert (key, age, product) not in liner_lines
                    liner_lines.add((key, age, product))
                    continue
            assert (key, age, product) in expected
            observed[key, age, product].append(quantity)
            if product in masses:
                assert row["inventory_role"] == "material_handoff" and not row["demand"] and not row["code"]
                assert row["location"] == "CH" and row["unit"] == "kilogram"
            else:
                assert row["inventory_role"] == "treatment" and row["code"] and isclose(float(row["demand"]), quantity)
                assert (row["code"], row["unit"]) == providers[row["design_database"], product]
            lines += 1
    assert reconciled({k: fsum(v) for k, v in observed.items()}, {k: fsum(v) for k, v in expected.items()})
    report = {"databases_checked": len(databases), "cohorts_checked": len(cohorts),
              "dry_charge_kg_per_bundle": masses, "handoff_events": events,
              "handoff_events_after_2050": after_2050, "media_inventory_lines_checked": lines}
    result = json.dumps(report, indent=2) + "\n"
    (folder / "fuel_catalyst_retirement_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
