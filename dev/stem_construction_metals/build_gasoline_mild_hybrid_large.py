"""Apply the Audi A7 48 V equipment to the gasoline or diesel car inventory."""

import argparse

from construction_inventory import scenario_inventory
from map_construction import RUN
from mild_hybrid_inventory import (
    ALTERNATOR_INSTALLED_KG, ENGINE_REFERENCE_KG, NOTTER, base_vehicle_rows, cable_masses, equipment_rows,
)

AUDI_A7 = "https://static.nhtsa.gov/odi/tsbs/2018/MC-10144688-9999.pdf#page=50"
AUDI_A8 = "https://static.nhtsa.gov/odi/tsbs/2018/MC-10144683-9999.pdf#page=25"
AUDI_BATTERY = "https://media.audi.com/is/content/audi/country/jp/ja/accessory_service/info_top/recycle/layer/kanrengyosya/asset/pdf/F2_A7_MHEV48.pdf#page=9"
AUDI_RATING = "https://www.audi.com/en/the-audi-a7-sportback-until-2025-progressive-in-design-and-technology-9831/facts-and-figures-9835"
AUDI_TDI_RATING = "https://media.audi.com/is/content/audi/nemo/mu/Catalog/New_A7_Sportback_brochure_2018.pdf#page=76"
AUDI_SHARED_SYSTEM = "https://www.audi.com/en/the-audi-a7-sportback-until-2025-progressive-in-design-and-technology-9831/the-new-audi-a7-sportback-sportiness-in-its-most-beautiful-form-9834"
VITESCO = "https://www.vitesco-technologies.com/getmedia/b2c6898c-caa7-42a1-9fb1-cf2f9ac3c0b8/210406_Solutions_Booklet.pdf#page=20"
BATTERY_KG = 8.92
BATTERY_KWH = 0.446
STARTER_GENERATOR_KG = 10.0
INVERTER_KG = 1.5
CONVERTER_KG = 2.5
SCOPE = (
    "One initial vehicle build using the Premise large gasoline car body and engine, "
    "with the Audi A7 55 TFSI electrical architecture as the mild-hybrid reference. "
    "Replace the conventional alternator while retaining the 12 V lead-acid battery "
    "and pinion starter. Include the first 48 V pack, belt starter-generator with inverter, "
    "48/12 V converter and incremental 48 V cable. The starter-generator mass and "
    "materials, pack chemistry and cable sizing use screening proxies. Additional "
    "coolant pump and belt-tensioner differences are unquantified. Retirement and direct "
    "glider factory biosphere emissions fall outside the refined-metal recipe."
)
DIESEL_SCOPE = (
    "One initial vehicle build using the Premise Medium diesel car as the body and engine proxy, "
    "with the 210 kW Audi A7 50 TDI 48 V system as the electrical reference. Audi documents the "
    "48 V architecture for both V6 variants. Reuse the 55 TFSI battery, starter-generator with "
    "inverter, 48/12 V converter and wiring estimates. Deduct the conventional alternator "
    "using the Medium diesel engine coefficient and keep its 12 V lead-acid battery and starter. "
    "Component masses and materials are proxies. The base engine has no separate diesel "
    "aftertreatment inventory. Coolant pump and belt-tensioner differences are unquantified. "
    "Retirement and direct glider factory biosphere emissions fall outside the refined-metal recipe."
)


def electrical_equipment(database):
    # A7 training drawings show the 48 V front-to-rear connection. Use an
    # effective 6 m of conductor, 35 mm² copper and 1.1 mm PVC insulation.
    cable_copper_kg, jacket_kg = cable_masses(6, 35, 1.1)
    inputs = (
        ("A6 first 48 V battery", "market for battery, Li-ion, NMC622, rechargeable",
         "battery, Li-ion, NMC622, rechargeable", "GLO", BATTERY_KG,
         "Audi A7 pack manual §8.2 gives 8.92 kg and 446 Wh. Use the NMC622 market as the pack chemistry proxy."),
        ("C29 belt starter-generator, machine", "traction powertrain production, permanent magnet motor",
         "traction powertrain, permanent magnet motor", "GLO", STARTER_GENERATOR_KG - INVERTER_KG,
         "Vitesco lists a comparable 12 kW, approximately 10 kg complete 48 V starter-generator. "
         "Assign 8.5 kg to the machine and use the linked permanent-magnet motor recipe as a materials proxy."),
        ("C29 belt starter-generator, integrated inverter", "market for inverter, for electric passenger car",
         "inverter, for electric passenger car", "GLO", INVERTER_KG,
         "Reserve 1.5 kg within the 10 kg integrated assembly for its inverter. "
         "Use the linked passenger-car inverter recipe as an electronics proxy."),
        ("A7 48/12 V DC converter", "converter production, road vehicle, auxiliary dc",
         "converter, road vehicle, auxiliary DC", "GLO", CONVERTER_KG,
         "Audi SSP 990593 identifies the shared converter architecture and SSP 970293 gives 2.5 kg and about 3 kW. "
         "Use the linked road DC/DC converter recipe."),
        ("Incremental 48 V cable conductor", "market for copper, cathode", "copper, cathode", "GLO", cable_copper_kg,
         "Screening estimate from 6 m of 35 mm² copper at 8,960 kg/m³. This is the incremental cable only."),
        ("Incremental 48 V cable drawing and fabrication", "metal working, average for copper product manufacturing",
         "metal working, average for copper product manufacturing", "RER", cable_copper_kg,
         "Generic fabrication service for the modelled copper conductor."),
        ("Incremental 48 V cable insulation", "market for polyvinyl chloride, suspension polymerised",
         "polyvinyl chloride, suspension polymerised", "RER", jacket_kg,
         "Use a 1.1 mm round polymer jacket over 6 m of 35 mm² conductor at 1,400 kg/m³."),
    )
    return equipment_rows(database, inputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fuel", choices=("gasoline", "diesel"), default="gasoline")
    fuel = parser.parse_args().fuel
    if fuel == "diesel":
        base_car = "passenger car, diesel, medium, EURO-6d"
        code = "audi-a7-50-tdi-48v-mild-hybrid-large-first-build"
        scope = DIESEL_SCOPE
        model_references = (
            ("Shared A7 V6 gasoline and diesel 48 V architecture", AUDI_SHARED_SYSTEM),
            ("A7 50 TDI power rating and mild-hybrid design, 210 kW", AUDI_TDI_RATING),
            ("A7 12 V starter and battery reference", AUDI_A7),
        )
    else:
        base_car = "passenger car, gasoline, large, EURO-6d"
        code = "audi-a7-48v-mild-hybrid-large-first-build"
        scope = SCOPE
        model_references = (
            ("Electrical architecture and retention of 12 V starter and battery", AUDI_A7),
            ("Model rating and mild-hybrid design, 250 kW", AUDI_RATING),
        )
    output = RUN / f"{fuel}_mild_hybrid_large"
    scenario_rows, anchor, archive_sha = base_vehicle_rows(base_car)
    for database, rows in scenario_rows.items():
        rows.extend(electrical_equipment(database))

    workbook = scenario_inventory(
        output, scenario_rows, anchor, database=f"stem-{fuel}-mild-hybrid-large",
        activity=f"passenger car, {fuel} mild hybrid, large, euro-6d, initial build",
        product=f"large {fuel} mild hybrid car, initial build", location="RER",
        code=code, source=model_references[0][1], scope=scope,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", scope),
        *model_references,
        ("Pack mass and energy, Audi A7 manual §8.2", AUDI_BATTERY),
        ("Pack energy, kWh", BATTERY_KWH),
        ("48/12 V converter data, Audi SSP 970293", AUDI_A8),
        ("Starter-generator analogue and assembly mass", VITESCO),
        ("Alternator materials and fabrication, Notter SI Table S2", NOTTER),
        ("Baseline engine dry hardware reference, kg", ENGINE_REFERENCE_KG),
        ("Alternator removed from the dry-engine reference, installed kg", ALTERNATOR_INSTALLED_KG),
        ("Source vehicle in each Premise database", base_car),
        ("Pinned engine archive SHA-256", archive_sha),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    docs.column_dimensions["A"].width = 57
    docs.column_dimensions["B"].width = 115
    path = output / f"{fuel}_mild_hybrid_large.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
