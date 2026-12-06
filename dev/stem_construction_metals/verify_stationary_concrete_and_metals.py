"""Verify the reconciliation of demolition fuel and bulk metal handoffs."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import fsum, isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_retirement_schedule import cohort_key, reconciled


COMBINED_CYCLE = {"ccgt", "ccgt_ccs"}
SUPPLEMENTED = {"ocgt", "gas_chp_ccs", "smr_initial", "smr_ccs_initial"}
EQUIPMENT = COMBINED_CYCLE | SUPPLEMENTED | {"coal_industry"}
CONCRETE = "waste concrete, not reinforced"
DIESEL = "diesel, burned in building machine"
SCRAP = {"iron scrap, unsorted", "aluminium scrap, post-consumer", "copper scrap, sorted, pressed"}


def embedded_diesel(market):
    """Read the Swiss market's on-site diesel rate in MJ per kg routed."""
    processes = [e for e in market.technosphere() if e.input["reference product"] == CONCRETE]
    assert len(processes) == 3 and isclose(fsum(-e["amount"] for e in processes), 1, rel_tol=1e-7)
    quantities = []
    suppliers = set()
    for route in processes:
        assert route.input["location"] == "CH" and route["amount"] < 0
        assert "energy for dismantling" in route.input["comment"]
        fuel, = [e for e in route.input.technosphere() if e.input["reference product"] == DIESEL]
        assert fuel.input["name"] == f"market for {DIESEL}" and fuel.input["unit"] == "megajoule"
        quantities.append(fuel["amount"])
        suppliers.add(fuel.input.key)
    assert len(set(quantities)) == 1 and quantities[0] > 0
    supplier, = suppliers
    return quantities[0], supplier


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {row["database"] for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]}
    keys = {(equipment, database) for equipment in EQUIPMENT for database in databases}
    concrete = {}
    fuel = {}
    metals = defaultdict(Counter)
    rates = {}
    for row in read_csv(folder / "retirement_recipes.csv"):
        equipment, database = row["equipment"], row["database"]
        key = equipment, database
        if key not in keys:
            continue
        product = row["product"]
        quantity = float(row["retirement_demand_per_bundle"])
        assert product not in {"waste steel", "waste aluminium", "waste copper"}
        if product == CONCRETE:
            assert key not in concrete and row["location"] == "CH" and quantity < 0
            concrete[key] = -quantity
            if database not in rates:
                rates[database] = embedded_diesel(bd.get_node(database=database, code=row["code"]))
        elif product == DIESEL:
            assert key not in fuel and row["unit"] == "megajoule"
            fuel[key] = row
        elif product in SCRAP:
            assert row["inventory_role"] == "scrap_at_cutoff" and quantity < 0
            metals[key][product] -= quantity
    assert concrete.keys() == metals.keys() == keys and rates.keys() == databases
    assert fuel.keys() == {key for key in keys if key[0] in COMBINED_CYCLE | SUPPLEMENTED}
    cancellations = {}
    supplements = {}
    target = 0.001528 * 42.8
    for key, row in fuel.items():
        equipment, database = key
        quantity = float(row["retirement_demand_per_bundle"])
        rate, supplier = rates[database]
        old = concrete[key] * rate
        if equipment in COMBINED_CYCLE:
            source = bd.get_node(database=database, code=row["source_parent_code"])
            original, = [e for e in source.technosphere() if e.input["reference product"] == DIESEL]
            assert original.input.key == supplier == (database, row["code"]) and original["amount"] == 148000000
            assert quantity == 0
            removed = float(row["removed_from_construction_per_bundle"])
            assert isclose(removed, old, rel_tol=1e-8)
            cancellations[key] = removed
        else:
            assert not float(row["removed_from_construction_per_bundle"])
            assert isclose(quantity + old, concrete[key] * target, rel_tol=1e-11)
            supplements[key] = quantity

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] in EQUIPMENT}
    events = defaultdict(Counter)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] not in EQUIPMENT or row["product"] not in SCRAP | {CONCRETE, DIESEL}:
                continue
            key = cohort_key(row)
            assert row["retirement_year"] == cohorts[key]["retirement_year"]
            assert row["design_database"] == cohorts[key]["design_database"]
            if row["product"] in SCRAP:
                assert row["inventory_role"] == "scrap_at_cutoff" and not row["demand"]
            events[key][row["product"]] += float(row["physical_quantity"])
    assert events.keys() == cohorts.keys()
    totals = defaultdict(Counter)
    for key, row in cohorts.items():
        design = row["equipment"], row["design_database"]
        quantities = {**metals[design], CONCRETE: concrete[design]}
        if design in supplements:
            quantities[DIESEL] = supplements[design]
        bundles = float(row["construction_bundles"])
        assert reconciled(events[key], {product: value * bundles for product, value in quantities.items()})
        totals[key[0]].update({
            "scrap_feed_kg": bundles * sum(metals[design].values()),
            "concrete_kg": bundles * concrete[design],
            "embedded_diesel_transferred_from_construction_mj": bundles * cancellations.get(design, 0),
        })

    report = {
        "design_databases": len(databases),
        "designs": len(EQUIPMENT),
        "installation_cohorts": len(cohorts),
        "cohorts_retiring_after_2050": sum(int(row["retirement_year"]) > 2050 for row in cohorts.values()),
        "concrete_market_demolition_mj_per_kg": sorted({rate for rate, _ in rates.values()}),
        "foen_target_demolition_mj_per_kg": target,
        "combined_cycle_phase_deductions_checked": len(cancellations),
        "net_demolition_supplements_checked": len(supplements),
        "scenario_totals": totals,
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "stationary_concrete_and_metals_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
