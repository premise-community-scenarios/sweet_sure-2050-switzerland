"""Reconstruct the initial HydroPilot equipment and record the first catalyst charge."""

import csv
from math import fsum, pi

from build_falkenhagen_methanation import CARBON, STAINLESS, WORKING, shell_mass
from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "hydropilot"
PSI = "https://www.psi.ch/en/cpe/hydropilot"
REPORT = "https://www.aramis.admin.ch/Texte/?ProjectID=41766&Sprache=en-US"
LAYOUT = "https://pubdb.bfe.admin.ch/de/publication/download/12459#page=78"
ALLOY = "https://www.specialmetals.com/documents/technical-bulletins/inconel/inconel-alloy-625.pdf"
CATALYST = "https://doi.org/10.1002/cctc.201500995"
SCOPE = (
    "Initial construction of the HydroPilot gasification process. Includes wet feed handling, the "
    "high-pressure feed pump, heat recovery and heating loop, salt separation, sulfur guard and "
    "reactor, gas-liquid separators, and dedicated process skids. The product basis is methane "
    "energy at the raw-gas outlet. The existing research building, downstream phosphorus recovery, "
    "gas upgrading, grid injection, operation, replacements and retirement are outside this recipe."
)


def main():
    rows = []

    def add(stage, component, amount, product, evidence, factor=1):
        rows.append((stage, component, amount, "kilogram", factor, f"market for {product}",
                     product, "GLO", "kilogram", evidence))

    def steel(stage, component, mass, grade, evidence):
        add(stage, component, mass, grade, evidence)
        add(stage, component + " fabrication", mass, WORKING[grade], "Generic fabrication of the installed steel.")

    def tube_mass(bore, wall, length, density):
        return pi * wall * (bore + wall) * length * density

    dry_alloy_mass = 0.0
    # The pilot report identifies equipment, pressure and temperature. The
    # dimensions below are for mass estimation. The vessel material is an analogy.
    nb_share, cr_share, mo_share, fe_share = 0.0365, 0.215, 0.09, 0.04
    ferroniobium_share = nb_share / 0.66
    alloy_materials = (
        ("nickel, class 1", 1 - nb_share - cr_share - mo_share - fe_share),
        ("chromium", cr_share),
        ("molybdenum", mo_share),
        ("ferroniobium, 66% Nb", ferroniobium_share),
        (CARBON, fe_share - (ferroniobium_share - nb_share)),
    )
    catalyst_bore, catalyst_length = 0.18, 2.4
    vessels = (
        ("Salt removal", "Heated salt separator and brine leg", 0.23, 0.045, 2.6),
        ("Sulfur removal", "High-pressure sulfur guard vessel", 0.14, 0.028, 1.4),
        ("Gasification", "High-pressure catalyst vessel", catalyst_bore, 0.035, catalyst_length),
        ("Heating and cooling", "Hot heat-recovery and superheating tubes", 0.022, 0.007, 36),
        ("Process piping", "Hot high-pressure pipework", 0.014, 0.005, 32),
    )
    for stage, component, bore, wall, length in vessels:
        mass = 1.25 * tube_mass(bore, wall, length, 8_440)
        dry_alloy_mass += mass
        evidence = (
            f"Estimate {bore:g} m bore, {wall * 1000:g} mm wall and {length:g} m length, with 25% for connections "
            "and closures. Use alloy 625 composition as a corrosion-resistant proxy and count the iron in ferroniobium."
        )
        for product, fraction in alloy_materials:
            add(stage, component, mass, product, evidence, factor=fraction)
        add(stage, component + " fabrication", mass, WORKING[STAINLESS],
            "Generic chromium-steel fabrication service as the alloy-working proxy.")

    for stage, component, mass, grade, basis in (
        ("Feed handling", "Slurry feed tank, mixing and screen", 260, STAINLESS, "Dedicated feed preparation at the pump inlet."),
        ("Feed handling", "High-pressure pump frame and gearbox", 175, CARBON, "Pump package before the heat-recovery train."),
        ("Feed handling", "High-pressure pump wetted head", 70, STAINLESS, "Wetted pump parts on the cold side."),
        ("Heating and cooling", "External hot-air heater and recirculation frame", 410, CARBON, "Frame and ductwork around the reported 100 kW electric heater."),
        ("Heating and cooling", "Cooler and coolant skid", 320, STAINLESS, "Process cooler, return headers and heat recovery on the cooler side."),
        ("Product separation", "High-pressure gas-liquid separator", 1.25 * tube_mass(0.18, 0.030, 1.2, 8_000), STAINLESS,
         "Cold high-pressure separator, estimated at 0.18 m bore, 30 mm wall and 1.2 m length with 25% for fittings."),
        ("Product separation", "Low-pressure separator and brine receiver", shell_mass(0.55, 1.5, 0.006) + 60, STAINLESS,
         "Low-pressure vessel shell estimate and 60 kg receiver allowance."),
        ("Site installation", "Dedicated skid and steel access framing", 1_550, CARBON, "Structural frame beneath and around the process skids shown in the PSI photograph."),
    ):
        steel(stage, component, mass, grade, basis + " Screening estimate from the project layout.")

    pump_and_heater_copper = 35
    add("Site installation", "Feed pump, recirculation fan and heater winding copper", pump_and_heater_copper,
        "copper, cathode", "Screening allowance for motor windings and busbars.")
    add("Heating and cooling", "Heater and hot pipe insulation", 190, "stone wool, packed",
        "Screening allowance for heater ductwork, hot equipment and pipe insulation.")
    add("Site installation", "Process cabling", 150, "cable, unspecified", "Screening allowance for installed power and control cabling.")
    add("Site installation", "Process controls and instrumentation", 45, "electronics, for control units",
        "Screening allowance for sensors, controls and protection equipment.")
    zinc_charge = pi * 0.14**2 / 4 * 1.2 * 1_100
    add("Initial media", "Zinc oxide sulfur guard", zinc_charge, "zinc oxide",
        "Project report identifies a ZnO-based absorber. Assume a 1.2 m fill at 1,100 kg/m³ and use ZnO as the media proxy.")
    catalyst_mass = pi * catalyst_bore**2 / 4 * catalyst_length * 475
    ru_fraction = 0.015
    ruthenium = catalyst_mass * ru_fraction
    add("Initial media", "Carbon support in first catalyst charge", catalyst_mass, "activated carbon, granular",
        "Estimate packed-bed mass at 475 kg/m³. Use 1.5% ruthenium from the range in comparable PSI catalyst tests.",
        factor=1 - ru_fraction)
    rows.append(("Initial media", "Refined ruthenium in first catalyst charge", ruthenium, "kilogram", "", "", "", "", "",
                 "Retain as direct metal demand. No ruthenium supplier is present in the scenario backgrounds."))

    wet_feed_kg_h = 110
    output_mw = wet_feed_kg_h / 1_000 * 0.6
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-hydropilot", activity="hydrothermal gasification plant construction, hydropilot",
        product="hydrothermal gasification plant, hydropilot", location="CH", code="hydropilot-110-kg-wet-feed",
        source=f"PSI HydroPilot project and final report summary. {PSI}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    unlinked_metals = (
        ("equipment", "metal", "kilogram_per_build", "kilogram_per_mw_methane", "basis"),
        ("hydropilot", "Ruthenium", ruthenium, ruthenium / output_mw, "Estimated first charge. No scenario supplier."),
    )
    with (DIRECTORY / "unlinked_refined_metals.csv").open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream, lineterminator="\n").writerows(unlinked_metals)

    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference rating", "PSI estimates 0.6–3 MW biomethane for 1–5 t/h of wet feed at commercial scale. Apply 0.6 MW/(t/h) to the 110 kg/h pilot rating as an LHV proxy. This is an extrapolation. The 100 kW in the flow diagram is the heater rating."),
            ("Product gas", "The pilot trials report up to 70 vol% methane. Use methane energy only and omit the effects of gas upgrading and recovery losses. No published full-load methane flow was established for this mapping."),
            ("Inventory basis", "PSI documents the process stages, pressure and temperature. Equipment dimensions and installed quantities are screening estimates. Alloy 625 is a corrosion-resistant analogue rather than a verified pilot grade."),
            ("Initial ruthenium", "Keep the estimated first catalyst charge in a separate direct-metal table pending a ruthenium supplier. The Brightway foreground includes the carrier and zinc oxide. The reported 100 kg is the manufactured catalyst batch."),
            ("Scale", "The conversion uses this pilot's material intensity per MW. No commercial-scale material reduction is assumed."),
        ),
        "Sources": (
            ("PSI technical data and commercial output estimate", PSI),
            ("SFOE project summary and campaign results", REPORT),
            ("SFOE technology monitoring, Fig. 5.13 photo and process flow diagram", LAYOUT),
            ("Alloy 625 composition and density", ALLOY),
            ("Corrosion and materials in the analogous VERENA pilot", "https://doi.org/10.3390/pr9030455"),
            ("Peng et al., related PSI ruthenium loading tests", CATALYST),
        ),
        "Quantity checks": (
            ("Rated wet feed, kg/h", wet_feed_kg_h),
            ("PSI commercial conversion ratio, MW per tonne/hour", 0.6),
            ("Estimated methane power, MW LHV", output_mw),
            ("Reference builds per GW methane output", 1_000 / output_mw),
            ("Estimated hot-section alloy 625 mass, kg", dry_alloy_mass),
            ("Alloy material fractions sum", fsum(fraction for _, fraction in alloy_materials)),
            ("First catalyst charge, kg", catalyst_mass),
            ("Unlinked ruthenium, kg per build", ruthenium),
            ("Distinct scenario suppliers", suppliers),
        ),
        "Unlinked metals": unlinked_metals,
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 53
        sheet.column_dimensions["B"].width = 109
    path = DIRECTORY / "hydropilot_66_kw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
