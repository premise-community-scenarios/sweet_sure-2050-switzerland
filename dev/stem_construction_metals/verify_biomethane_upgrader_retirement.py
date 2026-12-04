"""Reconcile the amine upgrader's final treatment to its installed equipment and solvent."""

import json
from collections import defaultdict
from csv import DictReader
from math import fsum, isclose, pi

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN
from verify_gasifier_retirement import collection
from verify_retirement_schedule import cohort_key, reconciled


EQUIPMENT = "biomethane"
SOLVENT = "spent aqueous MDEA solution"
POLYPROPYLENE = "waste polypropylene"
WOOD = "waste wood, untreated"


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    installed = defaultdict(dict)
    for row in read_csv(folder / "construction_demands.csv"):
        if row["equipment"] == EQUIPMENT:
            assert row["role"] == "existing_first_build" and float(row["demand_per_bundle"]) > 0
            installed[row["database"]][row["product"]] = float(row["demand_per_bundle"])

    # Independently reconstruct the construction proxy's floor and packing masses.
    floor = 12 * 3 * 0.028 * 650
    packing = pi * 0.45 ** 2 * 7 * 95
    assert floor == 655.2
    solvent = 2 * 1045
    solvent_power = 2 * (4.27 + 1.62)
    solvent_sulfate = (0.04 / 200) * (2 * 12.2)
    equipment_materials = {
        "plywood": floor,
        "polypropylene, granulate": packing,
        "cable, unspecified": 120,
        "electronics, for control units": 30,
        "copper, cathode": 33,
    }
    routed = defaultdict(lambda: defaultdict(float))
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] == EQUIPMENT:
            assert not row["replacement_lifetime_years"] and not row["component_lifetime_years"]
            assert float(row["deferred_replacement_treatment_per_bundle"]) == 0
            routed[row["database"]][row["inventory_role"], row["code"]] += float(row["retirement_demand_per_bundle"])
    assert installed.keys() == routed.keys()

    expected = defaultdict(dict)
    for database, quantities in installed.items():
        for product, amount in equipment_materials.items():
            model_amount = quantities[product] * (650 if product == "plywood" else 1)
            assert isclose(model_amount, amount, rel_tol=1e-11)
        steel = fsum(quantities[product] for product in ("steel, low-alloyed, hot rolled", "steel, chromium steel 18/8, hot rolled"))
        assert isclose(fsum(equipment_materials.values()) + steel, 18900, rel_tol=1e-11)

        links = [
            ("iron scrap, unsorted, Recycled Content cut-off", "GLO", "iron scrap, unsorted", "kilogram", "scrap_at_cutoff", -steel),
            ("copper scrap, sorted, pressed, Recycled Content cut-off", "GLO", "copper scrap, sorted, pressed", "kilogram", "scrap_at_cutoff", -33),
            ("treatment of waste wood, untreated, municipal incineration FAE", "CH", WOOD, "kilogram", "treatment", -floor * 0.925),
            ("treatment of waste polyurethane, municipal incineration FAE", "CH", "waste polyurethane", "kilogram", "treatment", -floor * 0.075),
            ("treatment of waste polypropylene, municipal incineration FAE", "CH", POLYPROPYLENE, "kilogram", "treatment", -packing),
            ("market for waste electric wiring", "CH", "waste electric wiring", "kilogram", "treatment", -120),
            ("market for used industrial electronic device", "CH", "used industrial electronic device", "kilogram", "treatment", -30),
            ("market for electricity, medium voltage", "CH", "electricity, medium voltage", "kilowatt hour", "treatment", solvent_power),
            ("market for sodium sulfate, anhydrite", "RER", "sodium sulfate, anhydrite", "kilogram", "treatment", solvent_sulfate),
        ]
        for name, location, product, unit, role, amount in links:
            provider = bd.get_node(database=database, name=name, location=location, product=product, unit=unit)
            expected[database][role, provider.key[1]] = amount
        expected[database]["material_handoff", ""] = -solvent
        freight = defaultdict(float)
        for product, mass in ((WOOD, floor), (POLYPROPYLENE, packing), ("hazardous waste, for incineration", solvent)):
            for code, rate in collection(database, f"market for {product}", product).values():
                freight[code] += mass * rate
        expected[database].update({("treatment", code): amount for code, amount in freight.items()})
        assert reconciled(routed[database], expected[database])

        operation = bd.get_node(database=database, name="biomethane production, from biogas upgrading, using amine scrubbing", location="CH")
        purchases = {exchange.input["reference product"]: exchange["amount"] for exchange in operation.technosphere()}
        assert purchases["monoethanolamine"] > 0
        assert SOLVENT not in purchases

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] == EQUIPMENT}
    scheduled = defaultdict(lambda: defaultdict(float))
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] != EQUIPMENT:
                continue
            key = cohort_key(row)
            assert int(row["retirement_year"]) == key[2] + 21
            role, code = row["inventory_role"], row["code"]
            assert row["design_database"] == cohorts[key]["design_database"]
            amount = float(row["demand"]) if role == "treatment" else -float(row["physical_quantity"])
            assert bool(row["demand"]) == (role == "treatment")
            if role == "material_handoff":
                assert row["product"] == SOLVENT and row["unit"] == "kilogram" and not code
            scheduled[key][role, code] += amount
    assert scheduled.keys() == cohorts.keys()
    for key, cohort in cohorts.items():
        amounts = expected[cohort["design_database"]]
        scale = float(cohort["construction_bundles"])
        assert reconciled(scheduled[key], {provider: amount * scale for provider, amount in amounts.items()})

    report = {
        "databases_checked": len(installed),
        "cohorts_checked": len(cohorts),
        "retirements_after_2050": sum(key[2] + 21 > 2050 for key in cohorts),
        "dry_equipment_kg_per_bundle": 18900,
        "aqueous_mdea_kg_per_bundle": solvent,
        "electrodialysis_kwh_per_bundle": solvent_power,
        "sodium_sulfate_kg_per_bundle": solvent_sulfate,
    }
    formatted = json.dumps(report, indent=2) + "\n"
    (folder / "biomethane_upgrader_retirement_validation.json").write_text(formatted)
    print(formatted, end="")


if __name__ == "__main__":
    main()
