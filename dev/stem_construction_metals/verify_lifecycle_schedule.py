"""Validate the linked timeline PDF and the main lifecycle inventory balances."""

from collections import Counter, defaultdict
from csv import DictReader
import gzip
import json
from math import fsum, isclose

import pymupdf

from schedule_lifecycle import MAINTENANCE, ORC_BASE_ASSET, OUTPUT, RETIREMENT, key, read


def near(actual, expected):
    return isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9)


def main():
    cohorts = {key(row): row for row in read(RETIREMENT / "retirement_cohorts.csv")}
    by_phase = defaultdict(set)
    event_ages = defaultdict(lambda: defaultdict(set))
    flows = defaultdict(lambda: defaultdict(list))
    totals = Counter()
    reviewed = {
        "wind_lubrication", "ccgt_remove_bundled_hot_section", "ccgt_hot_section", "ccgt_hot_section_spent_parts",
        "lfp_first_augmentation", "lfp_augmented_pack_retirement", "large_sofc_stack", "pv_inverter",
        "lfp_original_pack_swap", "lfp_original_pack_swap_discard", "lfp_supplemental_pack_swap",
        "lfp_supplemental_pack_swap_discard", "industrial_heat_pump_first_fill", "industrial_heat_pump_refill",
        "orc_chp_lubrication", "routine_road_service", "road_dry_vessel", "road_dry_vessel_final",
        "waste_grate_replacement", "waste_grate_replacement_discard", "waste_grate_replacement_retirement_offset",
        "stirling_burner", "road_bus_bev_battery", "road_bus_bev_battery_discard",
        "lifetime_routine_maintenance", "excluded_vehicle_maintenance",
        "osby_filter_material", "osby_filter_material_discard", "small_heat_pump_compressor",
        "small_heat_pump_compressor_discard", "smr_psa", "wind_gearbox", "wind_gearbox_discard",
    }
    road = {key(r, ("equipment", "database")): r for r in read(MAINTENANCE / "road_service_inventories.csv")}
    tanks = {key(r, ("equipment", "database")): r for r in read(MAINTENANCE / "road_tank_inventories.csv")}
    orc = {key(r, ("equipment", "database")): float(r["source_kg_oil_per_plant"])
           for r in read(MAINTENANCE / "gap_research/orc_existing_lubrication.csv")
           if r["operation_unit"] == "kilowatt hour"}
    lifetime = defaultdict(list)
    for name, case in (("transferred_service_demands", "lifetime_routine_maintenance"),
                       ("already_excluded_service_purchases", "excluded_vehicle_maintenance")):
        for row in read(MAINTENANCE / "reconciled" / f"{name}.csv"):
            if row["case_id"] == case:
                lifetime[key(row, ("equipment", "database", "case_id", "role"))].append(float(row["demand_per_bundle"]))
    with gzip.open(OUTPUT / "lifecycle_demands.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        for row in DictReader(stream):
            ident = key(row)
            cohort = cohorts[ident]
            phase, status, role = key(row, ("phase", "status", "inventory_role"))
            start, end = int(cohort["installation_year"]), int(cohort["retirement_year"])
            year = int(row["event_year"]) if row["event_year"] else None
            assert cohort["equipment"] == row["equipment"]
            if row["demand"]:
                assert row["code"] and status != "planned_only"
            if role in ("scrap_at_cutoff", "material_handoff", "physical_handoff", "direct_emission"):
                assert not row["demand"]
            if status == "planned_only":
                assert not row["code"] and not row["demand_per_bundle"] and row["basis"]
            if phase == "construction":
                assert year == start
            elif phase == "maintenance" and year:
                assert start < year < end
            elif phase == "end_of_life":
                assert year and year > start
            totals[phase, status] += 1
            by_phase[phase].add(ident)
            if row["case_id"] in reviewed:
                tag = row["case_id"], role
                event_ages[ident][tag].add(year)
                flows[ident][tag].append(float(row["demand_per_bundle"]))
    assert by_phase["construction"] == by_phase["end_of_life"] == cohorts.keys()
    # Imported exchange amounts carry enough rounding to shift the ratio by about 13 mg.
    assert all(isclose(float(row["source_kg_oil_per_turbine"]), 3150, abs_tol=0.001)
               for row in read(OUTPUT.parent / "gap_research" / "wind_existing_lubrication.csv"))
    counts = Counter()
    for ident, cohort in cohorts.items():
        asset = cohort["equipment"]
        first, last = int(cohort["installation_year"]), int(cohort["retirement_year"])
        dates, demand = event_ages[ident], flows[ident]
        source_key = asset, cohort["design_database"]
        if source_key in road:
            tag = "routine_road_service", "maintenance_purchase"
            assert dates[tag] == set(range(first + 1, last))
            assert near(fsum(demand[tag]), float(road[source_key]["lifetime_amount"]))
            counts["road_budgets_reconciled"] += 1
        if any(fragment in cohort["stem_variable"] for fragment in ("Heavy duty vehicles stock additions", "Light duty vehicles stock additions", "Coaches stock additions", "Urban buses stock additions")):
            for case in ("lifetime_routine_maintenance", "excluded_vehicle_maintenance"):
                for role in ("maintenance_purchase", "cancel_embedded_retirement", "previously_excluded_purchase"):
                    if source := lifetime.get((*source_key, case, role)):
                        tag = case, role
                        assert dates[tag] == set(range(first + 1, last - 1))
                        assert near(fsum(demand[tag]), fsum(source))
                        counts["heavy_road_source_role_balances"] += 1
        if source_key in tanks:
            tag = "road_dry_vessel", "part_purchase"
            assert dates[tag] == {first + 15}
            assert near(fsum(demand[tag]), float(tanks[source_key]["amount"]))
            assert dates["road_dry_vessel_final", "treatment"] == {last}
            counts["hydrogen_vessel_replacements"] += 1
        if asset in ORC_BASE_ASSET:
            source_amount = orc[ORC_BASE_ASSET[asset], cohort["design_database"]]
            assert near(fsum(demand["orc_chp_lubrication", "lubricant_purchase"]), source_amount)
            assert near(fsum(demand["orc_chp_lubrication", "treatment"]), -source_amount)
            counts["orc_lubricant_balances"] += 1
        if asset == "pump_industry":
            assert near(fsum(demand["industrial_heat_pump_first_fill", "refrigerant_purchase"]), 65)
            assert near(fsum(demand["industrial_heat_pump_refill", "refrigerant_purchase"]), 9.75)
            assert near(fsum(demand["industrial_heat_pump_refill", "direct_emission"]), 9.75)
            counts["industrial_heat_pump_r134a_balances"] += 1
        if asset == "electric_industry":
            assert dates["osby_filter_material", "replacement_material"] == set(range(first + 1, last))
            amount = fsum(demand["osby_filter_material", "replacement_material"])
            assert near(amount, (last - first - 1) * 0.01)
            assert near(fsum(demand["osby_filter_material_discard", "treatment"]), -amount)
            counts["cabinet_filter_balances"] += 1
        if asset in ("pump_home", "pump_services"):
            amount = (21.69 + 14.04 + 3.37) * 5 / 61 * (3 if asset == "pump_services" else 1)
            assert near(fsum(demand["small_heat_pump_compressor", "replacement_material"]), amount)
            assert near(fsum(demand["small_heat_pump_compressor_discard", "physical_handoff"]), -amount)
            counts["compressor_material_balances"] += 1
        if asset in ("smr_initial", "smr_ccs_initial"):
            assert sorted(demand["smr_psa", "part_purchase"]) == sorted(
                [50352.58148554136, 51878.417288133525] * (2 if asset == "smr_ccs_initial" else 1))
            counts["psa_renewal_balances"] += 1
        if asset.startswith("waste_"):
            introduced = fsum(demand["waste_grate_replacement", "replacement_material"])
            assert near(introduced, 40 * 134.4)
            assert near(fsum(demand["waste_grate_replacement", "transfer_to_service"]), -introduced)
            for role in ("treatment", "scrap_at_cutoff"):
                assert near(fsum(demand["waste_grate_replacement_discard", role]), -introduced)
                assert near(fsum(demand["waste_grate_replacement_retirement_offset", role]), introduced)
            counts["incinerator_grate_balances"] += 1
        if asset == "wood_chp_small":
            tag = "stirling_burner", "maintenance_purchase"
            assert dates[tag] == set(range(first + 1, last - 1))
            assert isclose(fsum(demand[tag]), 14, abs_tol=0.01)
            counts["stirling_burner_budgets"] += 1
        if asset.startswith("passenger bus, battery electric - overnight charging"):
            case = "road_bus_bev_battery"
            assert dates[case, "part_purchase"] == {first + 11}
            assert near(fsum(demand[case, "part_purchase"]), 399)
            offset = fsum(demand[case, "cancel_embedded_retirement"])
            assert offset > 0 and near(fsum(demand[f"{case}_discard", "treatment"]), -offset)
            assert dates[f"{case}_discard", "treatment"] == {first + 12}
            counts["battery_bus_pack_sensitivities"] += 1
        if asset == "wind":
            assert dates["wind_lubrication", "lubricant_purchase"] == set(range(first + 1, last))
            assert dates["wind_lubrication", "treatment"] == set(range(first + 2, last + 1))
            supplied = fsum(demand["wind_lubrication", "lubricant_purchase"])
            assert isclose(supplied, 3150, abs_tol=0.001)
            assert near(fsum(demand["wind_lubrication", "treatment"]), -supplied)
            assert dates["wind_gearbox", "replacement_material"] == {first + 10}
            assert near(fsum(demand["wind_gearbox", "replacement_material"]), 14500 / 2)
            assert near(fsum(demand["wind_gearbox_discard", "physical_handoff"]), -14500 / 2)
            counts["wind_cohorts"] += 1
        elif asset in ("ccgt", "ccgt_ccs"):
            assert near(fsum(demand["ccgt_remove_bundled_hot_section", "transfer_to_service"]), -12196)
            purchases = dates["ccgt_hot_section", "part_purchase"]
            assert dates["ccgt_hot_section_spent_parts", "material_handoff"] == {last, *(year + 1 for year in purchases)}
            assert near(fsum(demand["ccgt_hot_section", "part_purchase"]), 12196 * len(purchases) / 7.2)
            counts["ccgt_cohorts"] += 1
            counts["ccgt_replacements"] += len(purchases)
        elif asset in ("gas_fuel_cell_district", "gas_fuel_cell_industry"):
            assert dates["large_sofc_stack", "part_purchase"] == dates["large_sofc_stack", "cancel_embedded_retirement"] == {first + 6}
            assert near(fsum(demand["large_sofc_stack", "cancel_embedded_retirement"]), 702.4500122070312)
            counts["sofc_replacements_with_offsets"] += 1
        elif asset.startswith("battery_"):
            additions = demand["lfp_first_augmentation", "additional_pack"]
            if additions:
                amount, = additions
                assert near(amount, (21595.744680851065 if asset == "battery_residential_lfp" else 34553.1914893617) / 3)
                assert dates["lfp_augmented_pack_retirement", "treatment"] == {last}
                counts["lfp_augmentations"] += 1
                for block, scale in (("original", 3), ("supplemental", 1)):
                    case = f"lfp_{block}_pack_swap"
                    purchases = demand[case, "replacement_pack"]
                    assert all(near(quantity, amount * scale) for quantity in purchases)
                    assert dates[f"{case}_discard", "treatment"] == {year + 1 for year in dates[case, "replacement_pack"]}
                    counts[case] += len(purchases)
        elif asset.startswith("pv_"):
            expected = {"pv_utility": 75, "pv_commercial": 2, "pv_domestic": 1}
            assert near(fsum(demand["pv_inverter", "replacement_purchase"]), expected[asset])
            assert dates["pv_inverter", "replacement_purchase"] == {first + 15}
            counts["pv_inverter_replacements"] += 1
    expected = json.loads((OUTPUT / "validation.json").read_text(encoding="utf-8"))
    assert expected["lifecycle_rows"] == {f"{phase}/{status}": n for (phase, status), n in sorted(totals.items())}
    actual_triggers = {
        "ccgt_hot_section": counts["ccgt_replacements"],
        "lfp_first_augmentation": counts["lfp_augmentations"],
        "lfp_original_pack_swap": counts["lfp_original_pack_swap"],
        "lfp_supplemental_pack_swap": counts["lfp_supplemental_pack_swap"],
    }
    assert expected["dynamic_events"] == {case: number for case, number in actual_triggers.items() if number}
    pdf = OUTPUT / "STEM_technology_lifecycle_timelines.pdf"
    with pymupdf.open(pdf) as doc:
        outline = doc.get_toc()
        assert len(outline) == len({cohort["equipment"] for cohort in cohorts.values()}) == expected["technology_designs"]
        for _, _, page in outline:
            text = doc[page - 1].get_text()
            assert all(word in text for word in ("ASSET LIFECYCLE", "Installed", "End of life"))
        index_links = [link for i in range(1, outline[0][2] - 1) for link in doc[i].get_links()]
        assert len(index_links) == len(outline) and all(link.get("kind") == pymupdf.LINK_GOTO for link in index_links)
        counts["pdf_pages"] = len(doc)
        counts["pdf_technology_timelines"] = len(outline)
    result = {"cohorts_checked": len(cohorts), "rows_checked": sum(totals.values()), **counts}
    (OUTPUT / "independent_checks.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
