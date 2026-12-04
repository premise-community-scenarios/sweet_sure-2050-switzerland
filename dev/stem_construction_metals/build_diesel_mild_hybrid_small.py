"""Build the Sportage or Kuga 48 V system on the Medium diesel car."""

import argparse

from construction_inventory import scenario_inventory
from map_construction import RUN
from mild_hybrid_inventory import (
    ALTERNATOR_INSTALLED_KG, ENGINE_REFERENCE_KG, NOTTER, base_vehicle_rows, cable_masses, equipment_rows,
)

BASE_CAR = "passenger car, diesel, medium, EURO-6d"
KIA_MODELS = "https://press.kia.com/at/at/home/press-releases/2020/25-jahre-kia-sportage.html"
KIA_PACK = "https://press.kia.com/fr/fr/home/press-releases/2020/kia-motors-france-passe-a-l-hybridation-legere-sur-l-integralite.html"
KIA_STARTER = "https://preprod2-press.kia.com/ie/en/home/media-resouces/press-releases/2018/Kia_to_launch_new_diesel_48V_mild-hybrid_powertrain.html"
FORD_SPECS = "https://media.ford.com/content/dam/fordmedia/Europe/documents/productReleases/Kuga/Kuga_Euro_TechSpec.pdf#page=8"
FORD_LAUNCH = "https://media.ford.com/content/dam/fordmedia/Europe/documents/productReleases/Kuga/2019FordKuga_EU.pdf#page=3"
FORD_LAYOUT = "https://www.fordservicecontent.com/Ford_Content/Catalog/service_tip_files/EU-rescue-cards-all-carlines_deDEU.pdf#page=122"
FORD_BULLETIN = "https://www.tsbsearch.com/Ford/23-7111/220"
BOSCH_PACK = "https://www.bosch-mobility.com/en/solutions/batteries/48-v-battery/"
BOSCH_PACK_MASS = "https://www.bosch-mobility.com/media/global/solutions/passenger-cars-and-light-commercial-vehicles/powertrain-solutions/electric-drive/48-v-battery/ps_summary_48v-battery_en_150dpi_20210504.pdf#page=1"
VITESCO = "https://www.vitesco-technologies.com/getmedia/b2c6898c-caa7-42a1-9fb1-cf2f9ac3c0b8/210406_Solutions_Booklet.pdf#page=20"
AUDI_CONVERTER = "https://static.nhtsa.gov/odi/tsbs/2018/MC-10144683-9999.pdf#page=25"
STARTER_GENERATOR_KG = 10.0
INVERTER_KG = 1.5
CONVERTER_KG = 2.5
VEHICLE_SPECS = {
    "small": {
        "band": "60-100 kw",
        "model": "85 kW Sportage 1.6 CRDi mild-hybrid",
        "code": "kia-sportage-85kw-diesel-mild-hybrid-first-build",
        "source": KIA_PACK,
        "battery_kg": 0.44 * 6.0 / 0.360,
        "battery_basis": "Scale the Bosch 48 V pack analogue (6 kg per 0.360 kWh) to the Kia pack's 0.44 kWh.",
        "converter_basis": "Kia identifies a separate converter.",
        "auxiliary_scope": "Retain the 12 V battery and cold-start motor at their base amounts as a proxy for the smaller Kia units.",
        "references": (
            ("Kia diesel mild-hybrid versions, 12 kW starter-generator and converter", KIA_MODELS),
            ("0.44 kWh battery and installation below the boot floor", KIA_PACK),
            ("Auxiliary battery and cold-start motor", KIA_STARTER),
            ("Pack mass analogue, 6 kg per 0.360 kWh", BOSCH_PACK),
        ),
    },
    "medium": {
        "band": "100-140 kw",
        "model": "110 kW Ford Kuga 2.0 EcoBlue Hybrid",
        "code": "ford-kuga-110kw-diesel-mild-hybrid-first-build",
        "source": FORD_SPECS,
        "battery_kg": 10.0 * 6.0 / 8.0,
        "battery_basis": "Scale the 6 kg Bosch 48 V, 8 Ah pack analogue to the 10 Ah Ford pack in the same voltage class.",
        "converter_basis": "Ford service bulletin 23-7111 identifies a separate converter.",
        "auxiliary_scope": "Retain the base 12 V battery and starter as a modelling assumption.",
        "references": (
            ("110 kW diesel, 48 V 10 Ah battery and 11.5 kW starter-generator", FORD_SPECS),
            ("Starter-generator replacement of conventional alternator", FORD_LAUNCH),
            ("Rear 48 V battery layout", FORD_LAYOUT),
            ("Separate 48/12 V converter", FORD_BULLETIN),
            ("Pack mass analogue, 6 kg per 8 Ah at 48 V", BOSCH_PACK_MASS),
        ),
    },
}
SCOPE = (
    "Add the 48 V battery, starter-generator with inverter, separate 48/12 V converter and "
    "incremental 48 V wiring. Component masses, battery chemistry and motor materials use analogues. "
    "The inherited dry engine recipe has no separate diesel aftertreatment inventory. "
    "Belt and tensioner changes are unquantified. Retirement and direct glider factory biosphere "
    "emissions fall outside the refined-metal recipe."
)


def electrical_equipment(database, spec):
    # Both packs sit at the rear. Estimate the incremental front-to-rear
    # circuit as 6 m of 35 mm² copper with a 1.1 mm PVC jacket.
    cable_copper_kg, jacket_kg = cable_masses(6, 35, 1.1)
    return equipment_rows(database, (
        ("First 48 V pack", "market for battery, Li-ion, NMC622, rechargeable",
         "battery, Li-ion, NMC622, rechargeable", "GLO", spec["battery_kg"],
         f'{spec["battery_basis"]} Use NMC622 as the chemistry proxy.'),
        ("Belt starter-generator, machine", "traction powertrain production, permanent magnet motor",
         "traction powertrain, permanent magnet motor", "GLO", STARTER_GENERATOR_KG - INVERTER_KG,
         "The comparable 12 kW Vitesco starter-generator weighs about 10 kg with its inverter. "
         "Assign 8.5 kg to the machine and use the linked motor materials as a proxy."),
        ("Belt starter-generator, integrated inverter", "market for inverter, for electric passenger car",
         "inverter, for electric passenger car", "GLO", INVERTER_KG,
         "Allocate 1.5 kg within the 10 kg assembly to the inverter."),
        ("Separate 48/12 V DC converter", "converter production, road vehicle, auxiliary dc",
         "converter, road vehicle, auxiliary DC", "GLO", CONVERTER_KG,
         f'{spec["converter_basis"]} Use the 2.5 kg Audi converter as a mass analogue.'),
        ("Incremental 48 V cable conductor", "market for copper, cathode",
         "copper, cathode", "GLO", cable_copper_kg,
         "Estimate 6 m total conductor at 35 mm² and 8,960 kg/m³ for the rear-mounted pack."),
        ("Incremental 48 V cable fabrication", "metal working, average for copper product manufacturing",
         "metal working, average for copper product manufacturing", "RER", cable_copper_kg,
         "Generic fabrication service for the estimated copper conductor."),
        ("Incremental 48 V cable insulation", "market for polyvinyl chloride, suspension polymerised",
         "polyvinyl chloride, suspension polymerised", "RER", jacket_kg,
         "Estimate a 1.1 mm round polymer jacket over the conductor at 1,400 kg/m³."),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", choices=VEHICLE_SPECS, default="small", help="STEM vehicle power band")
    size = parser.parse_args().size
    spec = VEHICLE_SPECS[size]
    band = spec["band"]
    output = RUN / f"diesel_mild_hybrid_{size}"
    scope = (
        f'One initial vehicle build using the Premise Medium diesel car and the {spec["model"]} '
        f'electrical system. Remove the conventional alternator. {spec["auxiliary_scope"]} {SCOPE}'
    )
    scenario_rows, anchor, archive_sha = base_vehicle_rows(BASE_CAR)
    for database, rows in scenario_rows.items():
        rows.extend(electrical_equipment(database, spec))

    workbook = scenario_inventory(
        output, scenario_rows, anchor, database=f"stem-diesel-mild-hybrid-{size}",
        activity=f"passenger car, diesel mild hybrid, {band}, euro-6d, initial build",
        product=f"{band} diesel mild hybrid car, initial build", location="RER",
        code=spec["code"], source=spec["source"], scope=scope,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", scope),
        *spec["references"],
        ("Starter-generator assembly mass analogue", VITESCO),
        ("DC/DC converter mass analogue", AUDI_CONVERTER),
        ("Alternator materials and fabrication, Notter SI Table S2", NOTTER),
        ("Baseline engine dry equipment reference, kg", ENGINE_REFERENCE_KG),
        ("Alternator removed from the dry-engine reference, installed kg", ALTERNATOR_INSTALLED_KG),
        ("Source vehicle in each Premise database", BASE_CAR),
        ("Pinned engine archive SHA-256", archive_sha),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    docs.column_dimensions["A"].width = 73
    docs.column_dimensions["B"].width = 115
    path = output / f"diesel_mild_hybrid_{size}.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
