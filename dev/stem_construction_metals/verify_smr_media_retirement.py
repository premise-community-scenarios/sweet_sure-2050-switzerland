"""Verify the SMR spent-media timing, gross treatment and operating boundary."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import isclose, pi

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_gasifier_retirement import CARBON, CARBONATE, ELECTRICITY, carbon_burdens, collection, dry_zinc_treatment_rates
from verify_retirement_schedule import reconciled


SMR = "smr_initial"
CCS = "smr_ccs_initial"
WATER = "water, deionised"
ACID = "sulfuric acid"
SULFATE = "sodium sulfate, anhydrite"
CAUSTIC = "sodium hydroxide, without water, in 50% solution state"
HEAT = "heat, district or industrial, natural gas"
ZEOLITE = "waste zeolite"
TREATMENT_ROLES = {CARBON: "scrap_at_cutoff", ZEOLITE: "treatment"}
CAPTURE_OPERATION = "carbon dioxide, captured at hydrogen production plant, pre, pipeline 200km, storage 1000m"


def operation_boundary(database):
    """Confirm where the operating purchases and the existing solvent waste are booked."""
    solvent_waste = "spent solvent mixture"
    for capture in (False, True):
        name = "hydrogen production, steam methane reforming" + (", with CCS" if capture else "")
        node = bd.get_node(database=database, location="CH", name=name, product="hydrogen, gaseous, low pressure")
        inputs = {e.input["reference product"]: e["amount"] for e in node.technosphere()}
        assert all(inputs[product] > 0 for product in ("zinc oxide", "zeolite, powder", "nickel, class 1"))
        assert all(amount >= 0 for amount in inputs.values())
        if capture:
            capture_link, = [e.input for e in node.technosphere() if e.input["reference product"] == CAPTURE_OPERATION]
            assert capture_link.key[0] == database and inputs[CAPTURE_OPERATION] > 0
            waste, = [e for e in capture_link.technosphere() if e.input["reference product"] == solvent_waste]
            assert waste["amount"] < 0 and "degradation" in waste.get("comment", "").lower()
            assert waste.input["unit"] == "kilogram"
    return round(-waste["amount"], 12)


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}
    # Use the published source capacities independently of the retirement-ledger writer.
    h2_capacity = 1.5e6
    volume_scale = h2_capacity / 1.1e6
    mass_scale = h2_capacity * 0.08988 / 146780
    co2_scale = (h2_capacity / 24 / 100000) * (46.596 * 24) / 3564
    dry_bed = 2 * pi / 4 * 1.2**2 * (5 * 0.75) * 700 * h2_capacity / 24 / 100000
    primary_acid = 5.5 * 5 * 0.098079
    psa_mass = 111300 * mass_scale
    # Air Products pilot volume ratio and the source bulk densities, in kg/L.
    carbon_share = 3 * 0.44 / (3 * 0.44 + 2 * 0.68)
    psa_carbon = psa_mass * carbon_share
    psa_zeolite = psa_mass * (1 - carbon_share)
    # Table A-3 gives annual utility costs at a 9,600 lb/day feed capacity.
    feed = 9600 * 330 * 0.45359237
    high_temperature_burdens = {
        CAUSTIC: 6 / 25,
        ELECTRICITY: (53600 / 0.05) / feed,
        WATER: (400 / 0.20) * 1000 * 3.785411784 / feed,
        HEAT: (58100 / 3) * 1055.05585262 * 0.9 * 0.8 / feed,
    }
    # Scale the second leach to the estimated dry residue from the first leach.
    first_solution_litres = 10
    caustic = first_solution_litres * 0.200
    zinc_oxide = (18.5 / 100) * (1 + 15.999 / 65.38)
    second_solution_litres = 10 * (1 - zinc_oxide)
    acid = second_solution_litres * 0.180
    low_temperature_burdens = {
        CAUSTIC: caustic,
        ACID: acid,
        WATER: first_solution_litres * 1.19 - caustic / 0.5 + second_solution_litres * 1.11 - acid,
    }
    # Chen et al. Table 4 reports volume-based power and cost per tonne of salts removed.
    mdea_burdens = {ELECTRICITY: (4.27 + 1.62) / 1045, SULFATE: (0.04 / 200) * 12.2 / 1045}
    suppliers = {
        ELECTRICITY: ("market for electricity, medium voltage", "CH", "kilowatt hour"),
        CARBONATE: ("market for calcium carbonate, precipitated", "RER", "kilogram"),
        SULFATE: ("market for sodium sulfate, anhydrite", "RER", "kilogram"),
        CAUSTIC: (f"market for {CAUSTIC}", "RER", "kilogram"),
        WATER: ("market for water, deionised", "CH", "kilogram"),
        ACID: ("market for sulfuric acid", "RER", "kilogram"),
        HEAT: ("heat production, natural gas, at industrial furnace >100kW", "Europe without Switzerland", "megajoule"),
        ZEOLITE: ("market for waste zeolite", "CH", "kilogram"),
        CARBON: ("spent activated carbon, granular, Recycled Content cut-off", "GLO", "kilogram"),
    }
    reformer = {
        "Reformer: Zinc oxide guard": (36000 * mass_scale, 2, "spent SMR zinc oxide guard", dry_zinc_treatment_rates()),
        "Reformer: Primary reformer nickel catalyst": (20.4 * 950 * volume_scale, 5, "spent SMR nickel catalyst", {
            ACID: primary_acid, WATER: 5 * 1.312 - primary_acid,
        }),
        "Reformer: High-temperature shift catalyst": (
            28 * 1220 * volume_scale, 5, "spent SMR iron-chromium shift catalyst", high_temperature_burdens,
        ),
        "Reformer: Low-temperature shift catalyst": (
            8400 * mass_scale, 5, "spent SMR copper-zinc shift catalyst", low_temperature_burdens,
        ),
        "Reformer: Hydrogen PSA activated carbon": (psa_carbon, 10, CARBON, {}),
        "Reformer: Hydrogen PSA zeolite": (psa_zeolite, 10, ZEOLITE, {}),
    }
    capture = {
        "Capture: Final circulating aqueous MDEA solution": (
            315 * 1045 * co2_scale, 0, "spent aqueous MDEA solution", mdea_burdens,
        ),
        "Capture: Two CO2 dryer beds": (dry_bed, 4, ZEOLITE, {}),
    }
    rows = defaultdict(list)
    reactivation = defaultdict(list)
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] not in (SMR, CCS):
            continue
        if row["source"] == "scrap_processing" and row["material_basis_products"] == CARBON:
            reactivation[row["equipment"], row["database"]].append(row)
        elif row["material_basis_products"] in reformer.keys() | capture.keys():
            rows[row["equipment"], row["database"], row["material_basis_products"]].append(row)
    compared, degradation = Counter(), set()
    for database in databases:
        degradation.add(operation_boundary(database))
        freight = collection(database, "market for hazardous waste, for incineration", "hazardous waste, for incineration")
        rates = {product: amount for product, (_, amount) in freight.items()}
        providers = {
            product: bd.get_node(database=database, name=name, location=location, product=product, unit=unit).key[1]
            for product, (name, location, unit) in suppliers.items()
        }
        zeolite_market = bd.get_node(database=database, code=providers[ZEOLITE])
        disposal, = [e for e in zeolite_market.technosphere() if e.input["reference product"] == ZEOLITE]
        assert disposal["amount"] == -1 and disposal.input["location"] == "CH"
        assert disposal.input["name"] == "treatment of waste zeolite, inert material landfill"
        collection(database, zeolite_market["name"], ZEOLITE)
        reactivation_burdens = carbon_burdens(database, psa_carbon, freight)
        for equipment, life, specs in ((SMR, 20, reformer), (CCS, 25, reformer | capture)):
            for basis, (mass, interval, media, treatment_inputs) in specs.items():
                ages = tuple(range(interval, life, interval)) if interval else ()
                services = {media: -1} if media in TREATMENT_ROLES else {media: -1, **rates, **treatment_inputs}
                observed = rows[equipment, database, basis]
                assert len(observed) == len(services) and {row["product"] for row in observed} == services.keys()
                for row in observed:
                    product = row["product"]
                    assert isclose(float(row["material_basis_quantity_per_bundle"]), mass, rel_tol=1e-11)
                    assert tuple(map(int, filter(None, row["replacement_lifetime_years"].split(",")))) == ages
                    assert int(row["component_lifetime_years"] or 0) == (life if interval else 0)
                    assert isclose(float(row["retirement_demand_per_bundle"]), mass * services[product], rel_tol=1e-11)
                    assert isclose(float(row["deferred_replacement_treatment_per_bundle"]), mass * services[product] * len(ages), rel_tol=1e-11)
                    role = TREATMENT_ROLES.get(media, "material_handoff") if product == media else "treatment"
                    assert row["inventory_role"] == role
                    assert bool(row["code"]) == (role != "material_handoff")
                    if product in providers:
                        assert row["code"] == providers[product]
                    compared[equipment] += 1
            carbon_ages = tuple(range(10, life, 10))
            final, deferred = defaultdict(float), defaultdict(float)
            for row in reactivation[equipment, database]:
                assert int(row["component_lifetime_years"]) == life
                assert row["replacement_lifetime_years"] == ",".join(map(str, carbon_ages))
                key = row["inventory_role"], row["code"]
                final[key] += float(row["retirement_demand_per_bundle"])
                deferred[key] += float(row["deferred_replacement_treatment_per_bundle"])
                compared[equipment] += 1
            assert reconciled(final, reactivation_burdens)
            assert reconciled(deferred, {key: amount * len(carbon_ages) for key, amount in reactivation_burdens.items()})

    # Independently count physical media and dryer disposal events by cohort.
    equipment_cohorts = [row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] in (SMR, CCS)]
    expected = Counter()
    for row in equipment_cohorts:
        equipment = row["equipment"]
        specs = reformer if equipment == SMR else reformer | capture
        life, year = int(row["lifetime_years"]), int(row["installation_year"])
        for _, interval, product, _ in specs.values():
            ages = [*range(interval, life, interval), life] if interval else [life]
            for age in ages:
                expected[equipment, row["scenario"], year, year + age + 1, product] += 1
    media_products = {spec[2] for spec in (reformer | capture).values()}
    observed = Counter()
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] not in (SMR, CCS) or row["product"] not in media_products:
                continue
            observed[row["equipment"], row["scenario"], int(row["installation_year"]), int(row["retirement_year"]), row["product"]] += 1
            role = TREATMENT_ROLES.get(row["product"], "material_handoff")
            assert row["inventory_role"] == role
            assert bool(row["demand"]) == (role == "treatment")
    assert observed == expected
    report = {"databases_checked": len(databases), "cohorts_checked": len(equipment_cohorts), "routes_checked": compared,
              "events_checked": sum(observed.values()), "events_after_2050": sum(count for key, count in observed.items() if key[3] > 2050),
              "media_kg_per_bundle": {product: mass for mass, _, product, _ in (reformer | capture).values()},
              "psa_mass_fractions": {CARBON: carbon_share, ZEOLITE: 1 - carbon_share},
              "psa_media_kg_per_bundle": {CARBON: psa_carbon, ZEOLITE: psa_zeolite},
              "zinc_guard_treatment_per_kg_dry": dry_zinc_treatment_rates(),
              "high_temperature_shift_treatment_per_kg_dry": high_temperature_burdens,
              "low_temperature_shift_treatment_per_kg_dry": low_temperature_burdens,
              "mdea_treatment_per_kg_wet": mdea_burdens,
              "operating_degradation_waste_kg_per_kg_captured_CO2": sorted(degradation)}
    formatted = json.dumps(report, indent=2) + "\n"
    (folder / "smr_media_retirement_validation.json").write_text(formatted)
    print(formatted, end="")


if __name__ == "__main__":
    main()
