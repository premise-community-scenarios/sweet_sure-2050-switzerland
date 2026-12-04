"""Apply the Ford Fiesta's 48 V architecture to the Small or Medium gasoline car."""

import argparse

from construction_inventory import scenario_inventory
from map_construction import RUN
from mild_hybrid_inventory import (
    ALTERNATOR_INSTALLED_KG, ENGINE_REFERENCE_KG, NOTTER, base_vehicle_rows, cable_masses, equipment_rows,
)

FORD_SPECS = {
    "small": (92, "https://media.ford.com/content/dam/fordmedia/Europe/de/2022/05/Roadshow/Pressetext-Fiesta-Technische%20Daten-Mai2022.pdf#page=7"),
    "medium": (114, "https://media.lincoln.com/content/dam/fordmedia/Europe/documents/productReleases/Fiesta/FordFiesta2021_TechSpecs_EU.pdf#page=10"),
}
FORD_LAYOUT = "https://www.ford.co.uk/content/dam/guxeu/uk/documents/brochures/cars/BRO-new-fiesta.pdf#page=27"
FORD_LAUNCH = "https://media.ford.com/content/dam/fordmedia/Europe/documents/en/2021/2021FordFiesta_EU.pdf#page=3"
FORD_STARTER = "https://www.fordservicecontent.com/Ford_Content/Catalog/owner_information/CG3657en-202012-20201215133259.pdf#page=297"
FORD_BULLETIN = "https://www.tsbsearch.com/Ford/23-7111/220"
BOSCH_PACK = "https://www.bosch-mobility.com/media/global/solutions/passenger-cars-and-light-commercial-vehicles/powertrain-solutions/electric-drive/48-v-battery/ps_summary_48v-battery_en_150dpi_20210504.pdf#page=1"
VITESCO = "https://www.vitesco-technologies.com/getmedia/b2c6898c-caa7-42a1-9fb1-cf2f9ac3c0b8/210406_Solutions_Booklet.pdf#page=20"
AUDI_CONVERTER = "https://static.nhtsa.gov/odi/tsbs/2018/MC-10144683-9999.pdf#page=25"
BATTERY_KG = 6.0
STARTER_GENERATOR_KG = 10.0
INVERTER_KG = 1.5
CONVERTER_KG = 2.5
SCOPE = (
    "Replace the original alternator and retain the 12 V lead-acid battery "
    "and separate starter. Add one 48 V pack, belt starter-generator with inverter, separate "
    "48/12 V converter and incremental 48 V cable. The added masses and material recipes are "
    "proxies, including the pack chemistry and starter-generator magnet content. Belt and tensioner "
    "changes are unquantified. Retirement and direct glider factory biosphere emissions fall "
    "outside the refined-metal recipe."
)


def electrical_equipment(database):
    # Ford places the 48 V pack under the front passenger seat. Approximate
    # the incremental circuit as 3 m of 35 mm² copper with a 1.1 mm jacket.
    cable_copper_kg, jacket_kg = cable_masses(3, 35, 1.1)
    inputs = (
        ("First 48 V pack", "market for battery, Li-ion, NMC622, rechargeable",
         "battery, Li-ion, NMC622, rechargeable", "GLO", BATTERY_KG,
         "Use the published 6 kg Bosch 48 V, 8 Ah pack as a mass analogue and NMC622 as a chemistry proxy."),
        ("Belt starter-generator, machine", "traction powertrain production, permanent magnet motor",
         "traction powertrain, permanent magnet motor", "GLO", STARTER_GENERATOR_KG - INVERTER_KG,
         "The comparable 12 kW Vitesco permanent-magnet starter-generator weighs about 10 kg with its "
         "inverter. Assign 8.5 kg to the machine and use the linked motor recipe as a materials proxy."),
        ("Belt starter-generator, integrated inverter", "market for inverter, for electric passenger car",
         "inverter, for electric passenger car", "GLO", INVERTER_KG,
         "Allocate 1.5 kg of the 10 kg assembly to the inverter and use the linked inverter materials."),
        ("Separate 48/12 V DC converter", "converter production, road vehicle, auxiliary dc",
         "converter, road vehicle, auxiliary DC", "GLO", CONVERTER_KG,
         "Ford bulletin 23-7111 identifies a separate converter. Use the 2.5 kg Audi converter as a mass analogue."),
        ("Incremental 48 V cable conductor", "market for copper, cathode", "copper, cathode", "GLO", cable_copper_kg,
         "Estimate 3 m total conductor at 35 mm² and 8,960 kg/m³ using the Ford under-seat battery layout."),
        ("Incremental 48 V cable fabrication", "metal working, average for copper product manufacturing",
         "metal working, average for copper product manufacturing", "RER", cable_copper_kg,
         "Generic fabrication service for the estimated copper conductor."),
        ("Incremental 48 V cable insulation", "market for polyvinyl chloride, suspension polymerised",
         "polyvinyl chloride, suspension polymerised", "RER", jacket_kg,
         "Estimate a 1.1 mm round polymer jacket over the conductor at 1,400 kg/m³."),
    )
    return equipment_rows(database, inputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", choices=FORD_SPECS, default="small", help="Premise base car size")
    size = parser.parse_args().size
    rating, source = FORD_SPECS[size]
    base_car = f"passenger car, gasoline, {size}, EURO-6d"
    output = RUN / f"gasoline_mild_hybrid_{size}"
    scope = (
        f"One initial vehicle build using the Premise {size.title()} gasoline car "
        f"with the {rating} kW Fiesta 48 V architecture. {SCOPE}"
    )
    scenario_rows, anchor, archive_sha = base_vehicle_rows(base_car)
    for database, rows in scenario_rows.items():
        rows.extend(electrical_equipment(database))

    workbook = scenario_inventory(
        output, scenario_rows, anchor, database=f"stem-gasoline-mild-hybrid-{size}",
        activity=f"passenger car, gasoline mild hybrid, {size}, euro-6d, initial build",
        product=f"{size} gasoline mild hybrid car, initial build", location="RER",
        code=f"ford-fiesta-{rating}kw-mild-hybrid-{size}-first-build", source=source, scope=scope,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", scope),
        (f"Fiesta rating, {rating} kW, and battery location", FORD_LAYOUT),
        ("48 V, 8 Ah pack and 11.5 kW starter-generator specifications", source),
        ("Alternator replacement", FORD_LAUNCH),
        ("Separate conventional starter and mild-hybrid starter-generator circuits", FORD_STARTER),
        ("48 V system and separate converter service bulletin", FORD_BULLETIN),
        ("6 kg battery mass analogue", BOSCH_PACK),
        ("10 kg starter-generator assembly mass analogue", VITESCO),
        ("2.5 kg DC converter mass analogue", AUDI_CONVERTER),
        ("Alternator materials and fabrication, Notter SI Table S2", NOTTER),
        ("Baseline engine dry equipment reference, kg", ENGINE_REFERENCE_KG),
        ("Alternator removed from the dry-engine reference, installed kg", ALTERNATOR_INSTALLED_KG),
        ("Source vehicle in each Premise database", base_car),
        ("Pinned engine archive SHA-256", archive_sha),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    docs.column_dimensions["A"].width = 67
    docs.column_dimensions["B"].width = 115
    path = output / f"gasoline_mild_hybrid_{size}.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
