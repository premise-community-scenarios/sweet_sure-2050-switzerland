"""Check the BECCS operating deduction and the separate final amine treatment."""

import json
from collections import defaultdict
from csv import DictReader
from math import isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_gasifier_retirement import collection
from verify_retirement_schedule import cohort_key, reconciled


EQUIPMENT = "beccs"
OPERATION = "electricity production, at biomass-fired IGCC power plant, post, pipeline 200km, storage 1000m_biomass (CCS, BECCS)"
CAPTURE = "carbon dioxide, captured at wood burning power plant 20 MW post, pipeline 200km, storage 1000m"
BUILD = "construction, BIGCC power plant 450MW"
DISMANTLING = "dismantling, BIGCC power plant 450MW"
SOLVENT = "spent aqueous MEA solution"


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {row["database"] for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]}
    exclusions = {row["database"]: row for row in read_csv(folder / "operating_treatment_exclusions.csv")
                  if row["equipment"] == EQUIPMENT}
    assert exclusions.keys() == databases

    observed = defaultdict(lambda: defaultdict(float))
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] == EQUIPMENT:
            assert not row["replacement_lifetime_years"] and not row["component_lifetime_years"]
            observed[row["database"]][row["inventory_role"], row["code"]] += float(row["retirement_demand_per_bundle"])

    expected, output, charge = {}, {}, {}
    for database in databases:
        generator = bd.get_node(database=database, name=OPERATION, location="CH", product="electricity, high voltage")
        links = {exchange.input["name"]: exchange for exchange in generator.technosphere()}
        construction, dismantling, capture = (links[name] for name in (BUILD, DISMANTLING, CAPTURE))
        installed, original = float(construction["amount"]), float(dismantling["amount"])
        assert installed == original > 0 and generator["unit"] == "kilowatt hour"
        assert dismantling.input.key[1] not in {exchange.input.key[1] for exchange in construction.input.technosphere()}
        output[database] = 1 / installed
        annual_captured_kg = float(capture["amount"]) * output[database] / 25
        assert isclose(annual_captured_kg, 3852910800, rel_tol=1e-11)
        # Scale the VTT charge from 3.5 Mt/yr entering capture at 90% efficiency.
        charge[database] = annual_captured_kg * 80000 / (0.90 * 3.5e9 * 0.30)

        row = exclusions[database]
        assert row["operation_code"] == generator.key[1] and row["code"] == dismantling.input.key[1]
        assert row["operation_output_unit"] == "kilowatt hour"
        assert float(row["original_amount_per_unit_output"]) == original
        assert float(row["amount_to_add_per_unit_output"]) == -original
        assert float(row["treatment_units_per_bundle"]) == 1
        assert isclose(float(row["lifetime_output_per_bundle"]), output[database], rel_tol=1e-11)
        assert capture.input["unit"] == "kilogram"
        waste, = [exchange for exchange in capture.input.technosphere()
                  if exchange.input["reference product"] == "spent solvent mixture"]
        assert isclose(waste["amount"], -0.000227) and waste.input["location"] == "CH"

        freight = collection(database, "market for hazardous waste, for incineration", "hazardous waste, for incineration")
        amounts = {("treatment", code): charge[database] * rate for code, rate in freight.values()}
        amounts["material_handoff", ""] = -charge[database]
        amounts["treatment", dismantling.input.key[1]] = 1
        heat = bd.get_node(database=database, name="heat production, natural gas, at industrial furnace >100kW",
                           location="Europe without Switzerland", product="heat, district or industrial, natural gas", unit="megajoule")
        water = bd.get_node(database=database, name="market for water, deionised", location="CH", product="water, deionised", unit="kilogram")
        caustic = "sodium hydroxide, without water, in 50% solution state"
        alkali = bd.get_node(database=database, name=f"market for {caustic}", location="RER", product=caustic, unit="kilogram")
        # Integrals from Flø et al. Fig. 6–7 and the measured chemical charge over 46 t of solvent.
        amounts["treatment", heat.key[1]] = charge[database] * (91.7 * 3600) / 46000
        amounts["treatment", water.key[1]] = charge[database] * 29000 / 46000
        amounts["treatment", alkali.key[1]] = charge[database] * (4299 * 0.040) / 46000
        expected[database] = amounts
        assert reconciled(observed[database], amounts)

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] == EQUIPMENT}
    actual = defaultdict(lambda: defaultdict(float))
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] != EQUIPMENT:
                continue
            key = cohort_key(row)
            assert int(row["retirement_year"]) == key[2] + 26
            assert row["design_database"] == cohorts[key]["design_database"]
            role, code = row["inventory_role"], row["code"]
            amount = float(row["demand"]) if role == "treatment" else -float(row["physical_quantity"])
            if role == "material_handoff":
                assert row["product"] == SOLVENT and row["unit"] == "kilogram" and not row["demand"]
            actual[key][role, code] += amount
    assert actual.keys() == cohorts.keys()
    for key, row in cohorts.items():
        amounts, scale = expected[row["design_database"]], float(row["construction_bundles"])
        assert reconciled(actual[key], {provider: amount * scale for provider, amount in amounts.items()})

    report = {
        "databases_checked": len(databases),
        "cohorts_checked": len(cohorts),
        "retirements_after_2050": sum(key[2] + 26 > 2050 for key in cohorts),
        "operating_dismantling_deductions": len(exclusions),
        "source_lifetime_output_kwh_per_bundle_range": [min(output.values()), max(output.values())],
        "wet_mea_kg_per_bundle": round(min(charge.values()), 3),
        "gross_reclaiming_heat_mj_per_bundle": round(min(charge.values()) * 91.7 * 3600 / 46000, 2),
    }
    formatted = json.dumps(report, indent=2) + "\n"
    (folder / "beccs_retirement_validation.json").write_text(formatted)
    print(formatted, end="")


if __name__ == "__main__":
    main()
