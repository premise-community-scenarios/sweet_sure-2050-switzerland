"""Build the gasoline share of a capacity-rated methanol-to-gasoline plant."""

import csv
from math import fsum, pi, sqrt
from pathlib import Path

from build_falkenhagen_methanation import CARBON, STAINLESS, WORKING, pipe_mass, shell_mass
from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "ptl_gasoline"
VESSELS = Path(__file__).parent / "inputs/ptl_gasoline_vessels.csv"
REPORT = "https://task33.ieabioenergy.com/wp-content/uploads/sites/33/2022/06/Biomass_to_gasoline.pdf"
CLIC = "https://clic.psi.ch/datasets/gasoline-production-from-methanol-hydrogen-from-electrolysis-co2-from-dac-energy-allocation/versions/1.0.1/"
CAPITAL = "https://clic.psi.ch/datasets/methanol-production-facility-construction/versions/1.0.0/"
POUND = 0.45359237
SCOPE = (
    "Gasoline energy share of the initial build of an electro-methanol synthesis and methanol-to-gasoline "
    "train. Use the NREL conversion and finishing equipment as a screening proxy and add methanol-water "
    "distillation for the CO₂-based feed. Include the first synthesis and MTG catalyst fills, dedicated "
    "gasoline storage, compression, cooling, piping and site works. The incoming hydrogen and captured "
    "CO₂, construction of their supply plants, alkylation acid inventory, product-specific hydrofinishing "
    "beyond the NREL process, offsite works, replacements and retirement are outside the bundle."
)


def main():
    # Table 6 and Appendix E establish the rated gasoline stream on the
    # operating-hour basis. The biomass-derived feed train is outside the LCI.
    rated_feed_mw = 2_000_000 * 18.7 / 86_400
    gasoline_mw = rated_feed_mw * 0.377
    saleable_mw = rated_feed_mw * 0.426
    allocation = {"shared": gasoline_mw / saleable_mw, "gasoline": 1.0}
    gasoline_kg_h = (30_272 - 123) * POUND
    methanol_kg_h = 83_903 * POUND
    rows = []

    def add(stage, component, amount, product, evidence, scope="shared", location="GLO", unit="kilogram"):
        factor = allocation[scope]
        rows.append((stage, component, amount, unit, factor, f"market for {product}", product, location, unit,
                     f"{evidence} Allocation: {scope}."))
        if product in WORKING:
            service = WORKING[product]
            rows.append((stage, component + " fabrication", amount, "kilogram", factor,
                         f"market for {service}", service, "GLO", "kilogram", "Generic fabrication of the listed steel."))

    with VESSELS.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            diameter, length, wall = (float(row[key]) for key in ("diameter_m", "length_m", "wall_mm"))
            count = 2 if row["tag"] == "S-414/S-471" else 1
            add(row["stage"], f"{row['tag']} {row['description']}",
                count * shell_mass(diameter, length, wall / 1_000),
                CARBON if row["grade"] == "carbon" else STAINLESS,
                f"{row['source']} Use {count} vessel(s), {diameter:g} m by {length:g} m, {wall:g} mm walls, "
                "elliptical heads and 25% for fittings and supports.")

    # Use the specified space velocities to recover the first charges. The
    # CO₂ loop gas flow is estimated from stoichiometry and single-pass yield.
    methanol_kmol_h = methanol_kg_h / 32.04
    synthesis_gas_nm3_h = methanol_kmol_h * 4 * 22.414 / 0.30
    methanol_bed_m3 = synthesis_gas_nm3_h / 8_000
    methanol_catalyst_kg = methanol_bed_m3 * 1_150
    for product, parts, location in (
        ("copper oxide", 21.14, "GLO"),
        ("zinc oxide", 7.93, "GLO"),
        ("aluminium oxide, metallurgical", 3.96, "IAI Area, Western and Central Europe"),
    ):
        add("First charge", product + " in the methanol catalyst",
            methanol_catalyst_kg * parts / 33.03, product,
            "Table 22 sets 8,000 h⁻¹ GHSV. Estimate 30% single-pass conversion of the stoichiometric "
            "CO₂ + 3H₂ feed, 22.414 Nm³/kmol and 1,150 kg/m³ packed density. "
            "Use the relative oxide masses of the linked CLIC methanol synthesis inventory.",
            location=location)
    mtg_catalyst_kg = 84_353 * POUND / 1.84
    add("First charge", "First MTG zeolite charge", mtg_catalyst_kg, "zeolite, powder",
        "Table 22 gives 1.84 kg of fresh feed per kg of catalyst per hour. Use stream 1405 in PFD A1401 "
        "(PDF p. 103). Generic zeolite represents formulated ZSM-5.")

    add("Methanol synthesis", "R-490 heat recovery tube bundle and distributors",
        2_600 * 0.0025 * 8_000, CARBON,
        "Section 2.4 uses in-reactor steam generation. Estimate 2,600 m² of exchange surface and 2.5 mm effective steel wall.")
    for stage, label, surfaces, tube_steel in (
        ("Methanol synthesis", "Synthesis loop and recovery exchangers",
         {"H-416B": 332.69, "H-410F": 675.29, "H-410A": 700.95, "H-416A": 685.66, "H-410G": 114.22,
          "H-410C": 2_022.92, "H-410D": 924.03, "H-410E": 5_292.15, "H-411": 12_855.29}, CARBON),
        ("Methanol purification", "Degassing heat-recovery exchangers",
         {"H-505A": 496.49, "H-505D": 875.38, "H-505C": 3_058.17, "H-505B": 2_852.38}, STAINLESS),
        ("Gasoline conversion", "MTG heating and recuperation exchangers",
         {"H-1416": 3.49, "H-1401C": 1_295.25, "H-315A": 39.94, "H-1401A": 3_165.76,
          "H-1411B": 7_244.42, "H-1410": 99.85, "H-1401B": 541.17}, CARBON),
        ("Gasoline finishing", "Finishing heat-recovery exchangers",
         {"H-1505A": 69.79, "H-1506D": 517.25, "H-1508": 48.93, "H-1506B": 66.31,
          "H-1505B": 456.80, "H-1506A": 32.33, "H-1506C": 70.63}, STAINLESS),
    ):
        area_ft2 = fsum(surfaces.values())
        area = area_ft2 * 0.3048**2
        evidence = (f"Appendix G, PDF pp. 82–84. Sum of {area_ft2:,.2f} ft² of the preliminary exchange "
                    f"surfaces for {', '.join(surfaces)}.")
        add(stage, label + " tubes", area * 0.0018 * 8_000, tube_steel,
            evidence + " Use a 1.8 mm effective steel thickness.")
        add(stage, label + " shells and supports", area * 10, CARBON,
            evidence + " Estimate 10 kg of shells, ends and supports per m² of surface.")
    distillation_duty_mw = methanol_kg_h * 3.5098 / 3_600
    rectifier_area = distillation_duty_mw * 1e6 / (750 * 24)
    add("Methanol purification", "Additional methanol-water condenser and reboiler", 2 * rectifier_area * 24, STAINLESS,
        "Screening sizing using the CLIC steam duty of 3.5098 MJ/kg methanol for the reboiler. "
        "Use equal condenser duty, 750 W/(m² K), 24 K mean approach and 24 kg/m², including tubes and housings.")
    add("Gasoline finishing", "Column internals and local reboilers, condensers and product coolers", 39_000, STAINLESS,
        "Screening mass for tray decks, four dedicated reboilers, stabilization and rundown equipment from Appendix C. "
        "Covers the hardware outside the heat recovery network.")
    add("Gasoline conversion", "Reactor/regenerator cyclones, riser and catalyst circulation hardware", 27_000, STAINLESS,
        "PFD A1401 shows regeneration and circulation. Estimate installed alloy steel mass separate from the vessel shells.")
    add("Gasoline finishing", "R-1505 alkylation refractory lining", pi * 2 * 7 * 0.075 * 2_400,
        "refractory, high aluminium oxide, packed", "Appendix C specifies a refractory-lined reactor. Estimate 75 mm at 2,400 kg/m³.")

    for stage, component, mass in (
        ("Methanol synthesis", "Feed and recycle compression and condensate pumping", 82_000),
        ("Gasoline conversion", "Regenerator air supply, methanol feed pumps and circulation", 38_000),
        ("Gasoline finishing", "Process pumps and refrigeration packages", 28_000),
    ):
        for product, fraction in ((CARBON, 0.83), ("cast iron", 0.12), ("copper, cathode", 0.05)):
            add(stage, component, mass * fraction, product,
                "Screening rotating-equipment mass using the NREL equipment functions. "
                "Assume 83% steel, 12% cast iron and 5% copper. Feed compression supplies the synthesis loop from delivered feeds.")

    for component, flow_kg_h, density, days, height, wall, scope in (
        ("T-592 methanol feed buffer", methanol_kg_h, 790, 2, 14, 0.012, "shared"),
        ("T-1592 finished gasoline tank", gasoline_kg_h, 715, 5, 14, 0.010, "gasoline"),
    ):
        volume = flow_kg_h * days * 24 / (density * 0.85)
        diameter = sqrt(4 * volume / (pi * height))
        mass = 1.15 * pi * (diameter * height + diameter**2 / 2) * wall * 7_850
        add("Storage", component, mass, CARBON,
            f"Appendix C lists a carbon steel tank. Assume {days} days usable storage, "
            f"{density:g} kg/m³ density, 85% fill, {height:g} m height, {wall*1_000:g} mm plate and 15% fittings.", scope)

    for stage, label, area, thickness, scope in (
        ("Site works", "Conversion-area foundations, containment and pipe racks", 5_600, 0.35, "shared"),
        ("Site works", "Gasoline tank pad and containment", 950, 0.30, "gasoline"),
    ):
        volume = area * thickness
        add(stage, label, volume, "concrete, normal strength",
            f"Assume {area:,} m² of extent at {thickness:g} m equivalent depth.", scope, "CH", "cubic meter")
        add(stage, label + " reinforcement", volume * 110, "reinforcing steel",
            "Estimate 110 kg of embedded reinforcing steel per m³ of concrete.", scope)
    add("Site works", "Racks, access platforms and process structures", 5_600 * 34, CARBON,
        "Assume 34 kg of structural carbon steel per m² of served process area.")
    for component, length, diameter, wall, product in (
        ("Pressure and process lines", 2_100, 0.2191, 0.008, STAINLESS),
        ("Steam and low-pressure utility lines", 2_800, 0.273, 0.007, CARBON),
    ):
        add("Site works", component, 1.25 * pipe_mass(length, diameter, wall), product,
            f"Use {length:,} m of effective pipe, {diameter:g} m diameter and {wall*1_000:g} mm walls. Add 25% for fittings.")
    for component, amount, product in (
        ("Process insulation", 31_000, "stone wool, packed"),
        ("Power and instrumentation cabling", 26_000, "cable, unspecified"),
        ("Distributed instrumentation and controls", 2_000, "electronics, for control units"),
    ):
        add("Site works", component, amount, product, "Screening quantity for the synthesis and conversion stages.")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-ptl-gasoline", activity="methanol-to-gasoline plant construction, gasoline share",
        product="methanol-to-gasoline plant, gasoline share", location="CH", code="nrel-mtg-gasoline-energy-share",
        source=f"NREL/TP-5100-47594 with CLIC electro-methanol adaptation. {REPORT}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference capacity", "NREL Table 6 and Appendix E give 2,000 dry metric tonnes/day at "
             "18.7 MJ/kg biomass LHV and 37.7% gasoline efficiency. Use the resulting operating-hour gasoline output. "
             "The PFD product mass flow is an independent check on the implied gasoline heating value."),
            ("Energy allocation", "Use 37.7% divided by 42.6% from Appendix E for shared assets. "
             "LPG and negligible net electricity receive the remaining energy share. Gasoline storage and its pad are assigned in full."),
            ("Route transfer", "The NREL design starts with biomass. Take only the methanol synthesis, distillation, "
             "MTG conversion and finishing functions and size the initial methanol catalyst on a CO₂ and H₂ synthesis basis. "
             "The CLIC route uses a different product slate and capital denominator. The NREL gasoline/LPG split applies only to this proxy."),
            ("Source gaps", "NREL records equipment roles and rates. Shell dimensions, wall thicknesses and site works "
             "in the ledger are screening estimates. First methanol/MTG catalysts are included. The report's alkylation acid use "
             "is an operating dose and provides no first-fill mass. The CLIC legacy methanol capital unit has no verified plant capacity."),
        ),
        "Sources": (
            ("NREL fuel basis and design summary", REPORT + "#page=23"),
            ("NREL rated output and energy allocation, Appendix E", REPORT + "#page=77"),
            ("NREL equipment list, Appendix C", REPORT + "#page=64"),
            ("NREL first catalyst basis, Table 22", REPORT + "#page=43"),
            ("NREL stream 1405, methanol feed, PFD A1401", REPORT + "#page=103"),
            ("NREL streams 1590 and 1592, finished products, PFD A1503", REPORT + "#page=107"),
            ("NREL preliminary exchange areas, Appendix G", REPORT + "#page=82"),
            ("CLIC finished gasoline route", CLIC),
            ("CLIC methanol construction unit limitations", CAPITAL),
        ),
        "Quantity checks": (
            ("Gasoline rating, MW LHV", gasoline_mw),
            ("Shared gasoline energy allocation", allocation["shared"]),
            ("Finished gasoline excluding water, kg/h", gasoline_kg_h),
            ("Implied gasoline LHV, MJ/kg", gasoline_mw * 3_600 / gasoline_kg_h),
            ("Pure methanol into the MTG section, kg/h", methanol_kg_h),
            ("First methanol synthesis catalyst, kg before allocation", methanol_catalyst_kg),
            ("First MTG catalyst, kg before allocation", mtg_catalyst_kg),
            ("Placed concrete, m³ after allocation", fsum(amount for row, amount in zip(ledger, amounts, strict=True)
                                                        if row["product"] == "concrete, normal strength")),
            ("Plant equivalents per GW gasoline output", 1_000 / gasoline_mw),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 58
        sheet.column_dimensions["B"].width = 115
    path = DIRECTORY / "ptl_gasoline_163_19_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
