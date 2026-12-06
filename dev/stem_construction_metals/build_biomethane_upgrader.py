"""Estimate construction materials for the vendor-rated amine upgrading package."""

import csv
import math

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "biomethane_upgrader"
DATASHEET = "https://www.avesco.ch/fileadmin/user_upload/ProduktDaten_Amine_Scrubbing_EN_web_Avesco.pdf#page=2"
CONTAINER = "https://www.sogeco.com/en/containers/shipping-containers/40ft-high-cube-dry-container"
METHANE_LHV = "https://www.bmv.de/SharedDocs/EN/Documents/MKS/mfs-short-study-lng-as-alternative-fuels.pdf?__blob=publicationFile#page=94"
SCOPE = (
    "One packaged amine biogas upgrader at 250 Nm³/h raw gas input. Includes the "
    "enclosure, the columns, pretreatment and regeneration hardware within the package, "
    "and the associated piping, drives and controls. Feedstock digestion, external "
    "foundations, working liquids, operating energy, replacement and grid compression "
    "are outside the package scope."
)

CARBON_STEEL = ("steel, low-alloyed, hot rolled", "GLO", "kilogram")
STAINLESS = ("steel, chromium steel 18/8, hot rolled", "GLO", "kilogram")
COPPER = ("copper, cathode", "GLO", "kilogram")
POLYPROPYLENE = ("polypropylene, granulate", "RER", "kilogram")
METAL_WORKING = {
    CARBON_STEEL: "metal working, average for steel product manufacturing",
    STAINLESS: "metal working, average for chromium steel product manufacturing",
}


def casing_mass(diameter, height, thickness):
    """Shell, heads, and a screening allowance for attachments."""
    shell_area = math.pi * diameter * height + 1.38 * math.pi * diameter**2 / 2
    return shell_area * thickness * 8_000 * 1.4


def write_retirement_media():
    """Record the final solvent charge separately from the dry equipment inventory."""
    path = DIRECTORY / "retirement_media.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        table = csv.writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(("stage", "label", "amount", "unit", "factor", "target_unit", "evidence"))
        table.writerow(("Final media", "Aqueous MDEA", 2, "cubic meter", 1045, "kilogram",
                        f"The 250 Nm³/h vendor datasheet specifies 2 m³ of circulating MDEA/water. "
                        f"Use a representative aqueous-amine density of 1045 kg/m³. {DATASHEET}"))


def main():
    rows = []
    material_masses = []

    def add(label, mass, provider, evidence, factor=1):
        product, location, unit = provider
        material_masses.append(mass)
        rows.append(("Package materials", label, mass, "kg", factor,
                     f"market for {product}", product, location, unit, evidence))
        if provider in METAL_WORKING:
            service = METAL_WORKING[provider]
            rows.append(("Fabrication service", label, mass, "kg", 1,
                         f"market for {service}", service, "GLO", "kilogram",
                         "Generic metalworking for the material quantity above."))

    package_mass = 18_900
    reference_surface = 2 * (12.192 * 2.438 + 12.192 * 2.896 + 2.438 * 2.896)
    container_mass = 3_550 * (2 * (12 * 3 + 12 * 3 + 3 * 3)) / reference_surface
    floor_mass = 12 * 3 * 0.028 * 650
    add("Container structure", container_mass - floor_mass, CARBON_STEEL,
        "Scale the Sogeco 40-foot high-cube dry-container tare by the exterior area of the 12 × 3 × 3 m vendor housing and subtract the floor estimate.")
    add("Enclosure floor", floor_mass, ("plywood", "RER", "cubic meter"),
        "Assume a 28 mm floor and 650 kg/m³ plywood. Included in the container weight.", factor=1 / 650)

    for label, diameter, height, thickness in (
        ("Absorber and attachments", 0.9, 12, 0.006),
        ("Stripper and attachments", 0.75, 7, 0.006),
        ("Pretreatment vessel and attachments", 0.6, 2.5, 0.008),
    ):
        add(label, casing_mass(diameter, height, thickness), STAINLESS,
            f"Shell-area estimate at {diameter} m diameter, {height} m height and {thickness * 1000:g} mm wall. "
            "The datasheet supplies the 12 m absorber height. Other dimensions and the allowance for attachments are estimates.")
    add("Absorber packing", math.pi * 0.9**2 / 4 * 7 * 95, POLYPROPYLENE,
        "Screening estimate for 7 m of packed height and 95 kg/m³ of installed polymer packing. Packing material is unspecified.")

    for label, mass in (("Reboiler assembly", 900), ("Lean-rich heat exchanger", 600), ("Condenser and trim cooler", 300)):
        add(label + ", wetted parts", mass * 0.7, STAINLESS,
            "Screening component mass for the vendor's 162.5 kW thermal package. Assume 70% stainless for the wetted parts.")
        add(label + ", support", mass * 0.3, CARBON_STEEL,
            "Screening component mass. Assume 30% carbon steel for frames and supports.")

    # Representative mixed pipe runs sized around the reported DN 150 and DN 100 connections.
    pipe_mass = 1.2 * sum(length * math.pi * (diameter - wall) * wall * 7_850
                          for length, diameter, wall in ((50, 0.168, 0.003), (80, 0.114, 0.003), (100, 0.060, 0.003)))
    add("Wetted piping and valves", pipe_mass * 0.7, STAINLESS,
        "Screening pipe lengths of 50 m DN 150, 80 m DN 100 and 100 m DN 50. Add 20% for fittings and valves, with 70% stainless.")
    add("Utility piping and valves", pipe_mass * 0.3, CARBON_STEEL,
        "Balance of the estimated piping and valves, modeled as carbon steel.")

    drive_mass = 250 * 0.11 * 15
    add("Pumps, blowers and motors", drive_mass * 0.8, CARBON_STEEL,
        "Scale to the reported electrical demand using a screening 15 kg/kW installed motor and pump mass.")
    add("Drive wetted or corrosion-resistant parts", drive_mass * 0.12, STAINLESS,
        "Assume 12% stainless by mass in the aggregate pumping and motor equipment.")
    add("Motor windings and drive busbars", drive_mass * 0.08, COPPER,
        "Assume 8% winding and busbar copper in the aggregate pumping and motor equipment.")
    add("Control cabinet", 100, CARBON_STEEL, "First equipment fit. Cabinet mass is a screening estimate.")
    add("Controller and gas instrumentation", 30, ("electronics, for control units", "GLO", "kilogram"),
        "Vendor lists a Siemens S7 control system and gas analyzers. Electronics mass is a screening estimate.")
    add("Field cabling", 120, ("cable, unspecified", "GLO", "kilogram"),
        "Screening cable quantity for the package, separate from motor windings.")

    remainder = package_mass - math.fsum(material_masses)
    if remainder <= 0:
        raise ValueError("The itemized equipment exceeds the vendor package weight")
    add("Unitemized internals, utility equipment and supports", remainder * 0.8, CARBON_STEEL,
        "Close the mass to the vendor total. Assume 80% low-alloy steel in the unitemized balance.")
    add("Unitemized corrosion-resistant equipment", remainder * 0.2, STAINLESS,
        "Close the mass to the vendor total. Assume 20% stainless steel in the unitemized balance.")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location",
                         "target_unit", "decision"))
        writer.writerows(rows)

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-biomethane-upgrader", activity="biogas amine upgrading package construction, 250 nm3 per hour",
        product="biogas amine upgrading package, 250 nm3 raw biogas per hour", location="CH", code="amine-biogas-upgrader-250-nm3h",
        source=f"Hitachi Zosen Inova BioMethan 250 Nm³/h specification, with screening material estimates. {DATASHEET}",
        scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    raw_flow, methane_fraction, methane_recovery, lhv = 250, 0.51, 0.999, 35.8
    methane_flow = raw_flow * methane_fraction * methane_recovery
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Package weight", "Treat the declared 18,900 kg as the dry package mass. The datasheet does not specify whether liquid fill or any separately shipped tower is included."),
            ("Material split", "Vendor weight and container dimensions constrain the estimates. Individual equipment weights and grades are inferred. The remaining mass is allocated 80% to low-alloy steel and 20% to stainless steel."),
            ("Output capacity", "Use the vendor's 51 vol% raw-methane reference and up to 0.1% methane loss. Multiply recovered methane flow by the pure-methane LHV. Any CO₂ retained in the product contributes no fuel energy."),
            ("Application", "The reference amine technology matches the STEM operating route. This proxy ends at the vendor package's 50–150 mbar(g) outlet. Feed pretreatment beyond the package and network injection assets have no separate material provision."),
            ("Comparability", "The vendor gives no construction impact result and the workbook does not calculate the operating life cycle."),
        ),
        "Sources": (
            ("HZI BioMethan 250 Nm³/h specification via Avesco", DATASHEET),
            ("Datasheet PDF SHA-256", "27f5e58b864ecede6b24f4ed286697a9bc862e8dfef08e682bc762d310dd05ac"),
            ("Sogeco 40-foot high-cube tare and dimensions", CONTAINER),
            ("German transport ministry fuel heating values, Table 20", METHANE_LHV),
        ),
        "Quantity checks": (
            ("Raw biogas feed at design rate, Nm³/h", raw_flow),
            ("Raw gas methane volume fraction", methane_fraction),
            ("Methane recovery fraction", methane_recovery),
            ("Recovered methane output, Nm³/h", methane_flow),
            ("Methane LHV, MJ/Nm³", lhv),
            ("Rated biomethane output, MW LHV", methane_flow * lhv / 3600),
            ("Reported package mass, kg", package_mass),
            ("Modelled package mass, kg", math.fsum(material_masses)),
            ("Housing and floor mass, kg", container_mass),
            ("Unitemized mass allocated to steel, kg", remainder),
            ("Distinct scenario suppliers", suppliers),
        ),
        "Licence": (("Use", "Internal SWEET-SURE screening workbook. Public specifications cited, with links to a licensed ecoinvent 3.12 cutoff background."),),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 54
        sheet.column_dimensions["B"].width = 113
    path = DIRECTORY / "amine_upgrader_250_nm3h.xlsx"
    workbook.save(path)
    write_retirement_media()
    print(path)


if __name__ == "__main__":
    main()
