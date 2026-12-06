"""Reconcile installed materials and timed disposal for the 1 kWe SOFC CHP design."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import fsum, isclose

from audit_end_of_life import read_csv
from map_construction import RUN
from verify_gasifier_retirement import CARBONATE, ELECTRICITY, RAIL, ROAD, WATER, dry_zinc_treatment_rates
from verify_retirement_schedule import cohort_key, reconciled


EQUIPMENT = "gas_fuel_cell_micro_chp"
IRON = "iron scrap, unsorted"
COPPER = "copper scrap, sorted, pressed"
ALUMINIUM = "aluminium scrap, post-consumer"
CHROMIUM = "high-chromium SOFC alloy scrap"
INSULATION = "waste mineral wool, for final disposal"
ZINC = "spent SOFC zinc oxide sorbent"
REFORMER = "spent SOFC supported nickel reforming catalyst"
OXIDES = "spent SOFC nickel oxide and zirconia"
LSM = "spent SOFC lanthanum strontium manganite"
CAUSTIC = "sodium hydroxide, without water, in 50% solution state"
NITRIC = "nitric acid, without water, in 50% solution state"


def main():
    folder = RUN / "end_of_life"
    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] == EQUIPMENT}
    stack_events = defaultdict(list)
    for row in read_csv(folder / "stationary_stack_events.csv"):
        key = cohort_key(row)
        if key in cohorts:
            stack_events[key].append(row)
    assert cohorts.keys() == stack_events.keys()

    zinc_mass = 2.44
    reformer_mass = 0.19 + 0.93 + 0.01
    oxide_mass = 0.472 + 0.195
    # Mori et al. Table 5, after subtracting seals, cathode and transition layer.
    pilot_feed_kg = (5.06 - 0.48 - 0.24 - 0.24) / 1000
    nitric, caustic, water = (g / 1000 for g in (48.96, 9.61, 1568.38))
    stack = {
        IRON: -4.33, COPPER: -0.12, CHROMIUM: -9.853, INSULATION: -1.2,
        "waste rubber, unspecified": -0.1, LSM: -0.271, OXIDES: -oxide_mass,
        ELECTRICITY: 6.36 * oxide_mass / pilot_feed_kg,
        NITRIC: nitric * oxide_mass / pilot_feed_kg,
        CAUSTIC: caustic * oxide_mass / pilot_feed_kg,
        WATER: water * oxide_mass / pilot_feed_kg,
    }
    final_hardware = {
        IRON: -(23.35 + 2.74), COPPER: -5.84, ALUMINIUM: -1.21, CHROMIUM: -(11.21 + 9.20),
        INSULATION: -(2.85 + 0.84), "used industrial electronic device": -1.12, "waste polyethylene": -0.57,
        ROAD: 0.57 * 0.025769999250769615, RAIL: 0.57 * 0.0035600000992417336,
    }
    events = defaultdict(float)
    for key, cohort in cohorts.items():
        bundles = float(cohort["construction_bundles"])
        year = key[2]
        assert int(cohort["retirement_year"]) == year + 11
        for product, amount in final_hardware.items():
            events[key, year + 11, "", product] += amount * bundles
        for age in (2, 4, 6, 8, 10):
            date = year + age + 1
            events[key, date, "", ZINC] -= zinc_mass * bundles
            for product, rate in dry_zinc_treatment_rates().items():
                events[key, date, "", product] += rate * zinc_mass * bundles
            events[key, date, "", ROAD] += 0.025800000876188278 * zinc_mass * bundles
            events[key, date, "", RAIL] += 0.003599999938160181 * zinc_mass * bundles
        for age in (5, 10):
            date = year + age + 1
            acid_rate = 5.5 * 5 * 0.098079
            events[key, date, "", REFORMER] -= reformer_mass * bundles
            events[key, date, "", "sulfuric acid"] += acid_rate * reformer_mass * bundles
            events[key, date, "", WATER] += (5 * 1.312 - acid_rate) * reformer_mass * bundles
            events[key, date, "", ROAD] += 0.025800000876188278 * reformer_mass * bundles
            events[key, date, "", RAIL] += 0.003599999938160181 * reformer_mass * bundles
        for event in stack_events[key]:
            date = int(event["retirement_year"])
            number = event["stack_number"]
            assert date <= year + 11
            assert float(event["operating_equivalent_hours"]) <= 20000
            for product, amount in stack.items():
                events[key, date, number, product] += amount * bundles
            events[key, date, number, ROAD] += 0.025800000876188278 * oxide_mass * bundles
            events[key, date, number, RAIL] += 0.003599999938160181 * oxide_mass * bundles

    non_scoring = {ALUMINIUM, IRON, COPPER, CHROMIUM, OXIDES, LSM, ZINC, REFORMER}
    observed = defaultdict(float)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] != EQUIPMENT:
                continue
            product = row["product"]
            assert bool(row["demand"]) == (product not in non_scoring)
            amount = float(row["demand"]) if row["demand"] else -float(row["physical_quantity"])
            observed[cohort_key(row), int(row["retirement_year"]), row["stationary_stack_number"], product] += amount
    assert reconciled(observed, events)

    hardware_mass = -fsum(amount for amount in final_hardware.values() if amount < 0)
    stack_mass = -fsum(amount for amount in stack.values() if amount < 0)
    first_fit_mass = hardware_mass + stack_mass + zinc_mass + reformer_mass
    assert isclose(first_fit_mass, 79.041) and isclose(first_fit_mass + 0.353 + 0.75, 80.144)
    fits = Counter(len(rows) for rows in stack_events.values())
    report = {
        "cohorts_checked": len(cohorts),
        "stack_disposals": sum(len(rows) for rows in stack_events.values()),
        "stacks_per_installation": dict(sorted(fits.items())),
        "stack_disposals_after_2050": sum(int(row["retirement_year"]) > 2050 for rows in stack_events.values() for row in rows),
        "zinc_discharges": len(cohorts) * 5,
        "reformer_catalyst_discharges": len(cohorts) * 2,
        "first_fit_dry_kg": first_fit_mass,
        "stack_dry_kg": stack_mass,
        "pilot_electricity_kwh_per_stack": stack[ELECTRICITY],
    }
    formatted = json.dumps(report, indent=2) + "\n"
    (folder / "micro_sofc_retirement_validation.json").write_text(formatted)
    print(formatted, end="")


if __name__ == "__main__":
    main()
