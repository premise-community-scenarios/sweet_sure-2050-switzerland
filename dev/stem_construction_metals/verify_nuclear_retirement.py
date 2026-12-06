"""Verify the Gösgen repository volume transfer from operation to retirement."""

import json
from collections import defaultdict
from csv import DictReader
from math import isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import HERE, RUN, WINDOW
from verify_retirement_schedule import cohort_key, reconciled


VOLUME = 7727
LIFETIME_KWH = 3.11e11
REPOSITORY = "low level radioactive waste for final repository"
INERT = "inert waste, for final disposal"
NUCLEAR = "Electricity generation capacity|Nuclear Fuel|Nuclear power plants"
NUCLEAR_ADDITIONS = NUCLEAR.replace("capacity|", "capacity additions|")


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}
    records = {}
    for row in read_csv(folder / "operating_treatment_exclusions.csv"):
        if row["equipment"] != "nuclear":
            continue
        database = row["database"]
        assert database not in records
        operation = bd.get_node(database=database, code=row["operation_code"])
        assert operation["name"] == row["operation_name"] == "electricity production, nuclear, pressure water reactor"
        assert operation["location"] == row["operation_location"] == "CH"
        assert operation["reference product"] == row["operation_product"] == "electricity, high voltage"
        assert operation["unit"] == row["operation_output_unit"] == "kilowatt hour"
        supplies = list(operation.technosphere())
        final, = [e for e in supplies if e.input["reference product"] == REPOSITORY]
        interim, = [e for e in supplies if e.input["reference product"] == "low level radioactive waste"]
        spent, = [e for e in supplies if e.input["reference product"] == "spent nuclear fuel"]
        assert final.input.key == (database, row["code"])
        assert final.input["name"] == row["name"] == f"market for {REPOSITORY}"
        assert final.input["location"] == row["location"] == "GLO"
        assert final.input["unit"] == row["unit"] == "cubic meter"
        assert float(row["lifetime_output_per_bundle"]) == LIFETIME_KWH
        assert float(row["original_amount_per_unit_output"]) == final["amount"]
        assert all(not row[field] for field in (
            "original_amount_per_kg_hydrogen", "amount_to_add_per_kg_hydrogen", "lifetime_hydrogen_kg_per_bundle",
        ))
        deduction = float(row["amount_to_add_per_unit_output"])
        remaining = -(final["amount"] + deduction)
        assert isclose(deduction, 2.48e-8, rel_tol=0.002)  # Published rate is rounded to three significant figures.
        assert isclose(deduction * LIFETIME_KWH, VOLUME, rel_tol=1e-12) and remaining > 0
        assert isclose(remaining * LIFETIME_KWH + VOLUME, -final["amount"] * LIFETIME_KWH)
        assert float(row["treatment_units_per_bundle"]) == VOLUME
        assert interim["amount"] < 0 and spent["amount"] < 0
        records[database] = {
            "repository_code": row["code"],
            "original_repository_m3_per_kwh": -final["amount"],
            "retirement_share_m3_per_kwh": deduction,
            "residual_repository_m3_per_kwh": remaining,
            "operating_low_level_route_m3_per_kwh": -interim["amount"],
            "spent_fuel_kg_per_kwh": -spent["amount"],
        }
    assert records.keys() == databases

    recipes = defaultdict(dict)
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] != "nuclear":
            continue
        database, product = row["database"], row["product"]
        assert product not in recipes[database] and row["inventory_role"] == "treatment"
        amount = -float(row["retirement_demand_per_bundle"])
        if product == REPOSITORY:
            assert row["source"] == "operating_inventory_treatment" and row["code"] == records[database]["repository_code"]
            assert not float(row["removed_from_construction_per_bundle"])
        elif product == INERT:
            assert row["source"] == "linked_construction_exchange"
            assert -float(row["removed_from_construction_per_bundle"]) == amount
        recipes[database][product] = amount
    assert recipes.keys() == databases
    assert all(route == {INERT: 322000000, REPOSITORY: VOLUME} for route in recipes.values())

    source = {(row["scenario"], row["variables"]): row
              for row in read_csv(HERE / "inputs/stem_sps_baselines.csv") if row["variables"] in (NUCLEAR, NUCLEAR_ADDITIONS)}
    exclusions = {}
    for row in read_csv(folder / "opening_stock_exclusions.csv"):
        if row["equipment"] != "nuclear":
            continue
        scenario = row["scenario"]
        assert scenario not in exclusions and row["stem_variable"] == NUCLEAR_ADDITIONS
        assert row["installation_year"] == row["source_period_end"] == "2025"
        stock = source[scenario, NUCLEAR]
        opening = float(source[scenario, NUCLEAR_ADDITIONS]["2025"])
        assert opening == float(row["source_period_total"]) == float(stock["2025"]) == 2.973
        assert isclose(float(stock["2022"]), opening)
        exclusions[scenario] = {"opening_fleet_gw": opening, "excluded_annualized_slice_gw": float(row["annual_additions"])}
    assert exclusions.keys() == {r["scenario"] for r in catalogue["databases"]}

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] == "nuclear"}
    assert all(key[2] > 2025 for key in cohorts)
    schedules = defaultdict(dict)
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] != "nuclear":
                continue
            key = cohort_key(row)
            assert int(row["retirement_year"]) == key[2] + 41
            assert row["design_database"] == cohorts[key]["design_database"]
            assert row["inventory_role"] == "treatment" and row["product"] not in schedules[key]
            schedules[key][row["product"]] = -float(row["demand"])
    assert schedules.keys() == cohorts.keys()
    for key, row in cohorts.items():
        assert reconciled(schedules[key], {p: q * float(row["construction_bundles"])
                                          for p, q in recipes[row["design_database"]].items()})

    report = {
        "design_databases_checked": len(records),
        "installation_cohorts_checked": len(cohorts),
        "retirement_years": sorted({int(row["retirement_year"]) for row in cohorts.values()}),
        "reference_lifetime_output_kwh": LIFETIME_KWH,
        "repository_transfer_m3_per_reference_plant": VOLUME,
        "existing_inert_treatment_kg_per_reference_plant": 322000000,
        "transfer_scope": "Apply the operating deduction only to production attributed to the scheduled new cohorts.",
        "opening_stock_excluded": exclusions,
        "databases": records,
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "nuclear_repository_transfer_validation.json").write_text(result)
    print(json.dumps({k: v for k, v in report.items() if k != "databases"}, indent=2))


if __name__ == "__main__":
    main()
