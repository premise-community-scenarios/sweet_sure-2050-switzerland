"""Reconstruct a screening inventory for the GAYA waste-to-methane plant."""

import csv
from math import fsum, hypot, pi

from build_falkenhagen_methanation import CARBON, STAINLESS, WORKING, pipe_mass, shell_mass
from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "gaya_waste_gasification"
RATING_MW = 0.4
REACTOR = "https://doi.org/10.1016/j.jcou.2021.101610"
LAYOUT = "https://www.ieabioenergy.com/wp-content/uploads/2023/10/4-1_Maheut-ENGIE-Gaya_final.pdf#page=5"
PERMIT = (
    "https://www.rhone.gouv.fr/contenu/telechargement/61443/416588/file/"
    "Plateforme%20GAYA_Projets%20nouveaux%20intrants_DAEU_Dossier%20consultation%20publique.pdf"
)
GRADE = "https://www.outokumpu.com/en/products/product-ranges/supra"
SCOPE = (
    "Initial construction of a Swiss proxy based on the Saint-Fons GAYA demonstration plant. "
    "Includes solid feed handling, fluidised-bed gasification and combustion, syngas and flue-gas "
    "cleaning, methanation, initial fixed media and dedicated site works. The gas outlet is at "
    "the plant. Research offices, shared site services, gas-grid injection, feedstock production, "
    "operation, replacements, and end-of-life fall outside the inventory."
)


def main():
    rows = []

    def add(stage, component, amount, product, evidence, location="GLO", unit="kilogram", factor=1):
        rows.append((stage, component, amount, unit, factor, f"market for {product}", product, location, unit, evidence))

    def steel(stage, component, mass, grade, evidence):
        add(stage, component, mass, grade, evidence)
        add(stage, component + " fabrication", mass, WORKING[grade], "Generic fabrication of the installed steel.")

    # The published 5.4 m length covers both sections. Their individual lengths and wall are estimated.
    bed_diameter, freeboard_diameter = 0.30, 0.69
    reactor_length, bed_length, transition_length, wall = 5.4, 2.1, 0.4, 0.008
    freeboard_length = reactor_length - bed_length - transition_length
    reactor_area = pi * (bed_diameter * bed_length + freeboard_diameter * freeboard_length
                         + 0.345 * (bed_diameter**2 + freeboard_diameter**2))
    transition_slant = hypot(transition_length, (freeboard_diameter - bed_diameter) / 2)
    reactor_area += pi * (bed_diameter + freeboard_diameter) / 2 * transition_slant
    reactor_shell = reactor_area * wall * 8_000 * 1.25
    coil = 45 * pi * (0.025 - 0.002) * 0.002 * 8_000
    reactor_316ti = reactor_shell + coil + 40

    # Use nominal 18/8 steel and metal additions to approximate the reported 316Ti grade.
    nickel_share, molybdenum_share, titanium_share = 0.109, 0.021, 0.004
    base = (1 - nickel_share - molybdenum_share - titanium_share) / (1 - 0.08)
    for product, share in (
        (STAINLESS, base),
        ("nickel, class 1", nickel_share - 0.08 * base),
        ("molybdenum", molybdenum_share),
        ("titanium sponge", titanium_share),
    ):
        add("Methanation", "316Ti reactor shell, heat exchanger and internals", reactor_316ti, product,
            "Hervy et al. report 5.4 m overall length, 0.30 m and 0.69 m bores and grade 316Ti. Assume 2.1 m lower section, 0.4 m transition, 8 mm walls, 25% attachments, a 45 m tube bundle and 40 kg internals. The 316Ti material split follows the Outokumpu grade data.", factor=share)
    add("Methanation", "Reactor fabrication", reactor_316ti, WORKING[STAINLESS], "Forming and fabrication of the reactor and internals.")

    catalyst = pi * bed_diameter**2 / 4 * 1.0 * 850
    add("Initial media", "Nickel in first catalyst bed", catalyst, "nickel, class 1",
        "Permit PJ49bis specifies 40% NiO. Calculate metallic nickel from NiO stoichiometry. Estimate a 1 m settled bed and 850 kg/m³ bulk density.",
        factor=0.40 * 58.6934 / (58.6934 + 15.999))
    add("Initial media", "Alumina support in first catalyst bed", catalyst, "aluminium oxide, non-metallurgical",
        "Represent the remaining 60% of the catalyst as alumina. The permit specifies the NiO fraction.",
        "IAI Area, Western and Central Europe", factor=0.60)
    add("Initial media", "First activated-carbon charge", pi * 0.5**2 / 4 * 1.2 * 480, "activated carbon, granular",
        "Permit PJ7 identifies one fixed bed. Assume a 0.5 m bore, 1.2 m fill and 480 kg/m³ bulk density.")
    add("Initial media", "First zinc-oxide guard charge", pi * 0.35**2 / 4 * 0.8 * 1_100, "zinc oxide",
        "Permit PJ7 identifies an oxide guard. Assume a 0.35 m bore, 0.8 m fill and 1,100 kg/m³ bulk density.")

    # The two interconnected hot vessels are a dual fluidised bed, with a common vent and heat train.
    hot_vessels = (("Gasifier", 1.0, 4.8), ("Char combustor", 0.85, 4.8))
    for component, diameter, length in hot_vessels:
        steel("Gasification", component + " shell", shell_mass(diameter, length, 0.010), CARBON,
              "Estimate external dimensions and a 10 mm wall for the hot vessel visible in the ENGIE layout.")
        lining = pi * ((diameter / 2)**2 - (diameter / 2 - 0.11)**2) * length * 2_200
        add("Gasification", component + " lining", lining, "refractory, high aluminium oxide, packed",
            "Estimate a 110 mm lining at 2,200 kg/m³ on the vessel barrel.")
    steel("Gasification", "Bed transfer ducts, cyclone and ash hopper", 950, CARBON,
          "Approximate the solids handling of the dual fluidised bed with an installed mass allowance.")
    steel("Feed handling", "Hopper, screen, feed screws and conveyors", 2_900, CARBON,
          "ENGIE slide 5 identifies feed weighing, storage and preparation. Use an installed equipment allowance for delivered dry pellets.")

    for component, count, diameter, length in (
        ("Oil and water absorption columns", 2, 0.55, 3.0),
        ("Activated-carbon and ZnO vessels", 2, 0.5, 1.8),
        ("Methane condensate and drying vessels", 2, 0.45, 1.5),
    ):
        steel("Gas treatment", component, count * shell_mass(diameter, length, 0.006), STAINLESS,
              "Permit PJ7 describes syngas cleanup. Column and product conditioning dimensions are screening estimates.")
    steel("Gas treatment", "Gas recuperation, heat rejection and process steam hardware", 1_800, STAINLESS,
          "Approximate heat exchange, drying and steam equipment from the dual-bed and cooled methanation layout.")
    steel("Waste adaptation", "Baghouse, flue-gas reagent handling, gas supply fittings and stack", 2_600, CARBON,
          "Permit PJ7 describes an existing bag filter and the waste-feed modifications. Count the installed train once.")
    steel("Site installation", "Process-side pipes and fittings", 1.25 * pipe_mass(150, 0.0889, 0.004), STAINLESS,
          "Estimate 150 m of DN 80 pipe and add 25% for fittings.")
    for product, fraction in ((CARBON, 0.80), (STAINLESS, 0.13), ("copper, cathode", 0.07)):
        add("Site installation", "Process pumps, blowers and motors", 1_850, product,
            "Estimated total installed rotating assembly mass with a screening material split.", factor=fraction)
    tower_steel = 4 * 12 * 37 + 64 * 22 + 60 * 45
    steel("Site installation", "Tower, walkways and access steel", tower_steel, CARBON,
          "ENGIE slide 5 shows the multi-level process structure. Estimate four 12 m columns, 64 m of beams and 60 m² of platforms.")
    add("Site installation", "Dedicated process cabling", 280, "cable, unspecified", "Screening allowance for power and signal cabling.")
    add("Site installation", "Process controls and instruments", 65, "electronics, for control units", "Screening mass for dedicated controls and measurement.")
    add("Site installation", "Hot piping and vessel insulation", 370, "stone wool, packed", "Estimate 100 m² of insulated process surface with 50 mm insulation at 74 kg/m³.")
    concrete = 9 * 8 * 0.40 + 10 * 5 * 0.30 + 6 * 5 * 0.30
    add("Site installation", "Dedicated equipment foundations", concrete, "concrete, normal strength",
        "Estimate three pads for the tower, feed equipment and gas treatment using thicknesses of 0.30 to 0.40 m. Swiss supply proxy.", "CH", "cubic meter")
    add("Site installation", "Reinforcement in dedicated foundations", concrete * 90, "reinforcing steel",
        "Assume 90 kg rebar per m³ of placed concrete.")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-gaya-waste-gasification", activity="renewable waste gasification plant construction, gaya",
        product="renewable waste gasification plant, gaya", location="CH", code="gaya-srf-demonstration-400-kw",
        source=f"Hervy et al. (2021), ENGIE GAYA project layout and environmental application. {REACTOR}",
        scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference rating", "Use 0.4 MW SNG as nominal LHV output for the STEM conversion. The reactor publication gives 400 kW SNG without an explicit heating-value convention in the capacity statement. An HHV interpretation gives about 0.36 MW LHV."),
            ("Measured and inferred quantities", "The reactor bores, overall length and grade are published. Section lengths, wall, support steel and other component geometries and masses are screening assumptions. The ledger gives the basis for each quantity."),
            ("Scale", "Use one reference build for each 0.4 MW added. A commercial plant can have a different material intensity per MW. This proxy includes dedicated process works and excludes the demonstration platform's laboratory and general site infrastructure."),
        ),
        "Sources": (
            ("Hervy et al. (2021), reactor specifications and rating", REACTOR),
            ("ENGIE (2023), slide 5, equipment and site layout", LAYOUT),
            ("Environmental application PJ7 and PJ49bis", PERMIT + "#page=174"),
            ("Outokumpu, grade 316Ti typical composition", GRADE),
            ("Swiss Federal Office of Energy comparison, Table 5.2", "https://pubdb.bfe.admin.ch/de/publication/download/12459#page=69"),
        ),
        "Quantity checks": (
            ("Nominal methane output, MW", RATING_MW),
            ("Reference builds per GW methane output", 1_000 / RATING_MW),
            ("Estimated reactor shell and attachments, kg", reactor_shell),
            ("Estimated total 316Ti in methanation reactor, kg", reactor_316ti),
            ("Estimated first methanation catalyst charge, kg", catalyst),
            ("Dedicated foundation concrete, m³", concrete),
            ("Low-alloy steel, kg", fsum(amount for row, amount in zip(ledger, amounts, strict=True) if row["product"] == CARBON)),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 53
        sheet.column_dimensions["B"].width = 109
    path = DIRECTORY / "gaya_0_4_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
