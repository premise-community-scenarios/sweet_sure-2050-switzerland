"""Reconstruct the new Falkenhagen methanation equipment from the project records."""

import csv
import math

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "falkenhagen_methanation"
COMMISSIONING = "https://www.storeandgo.info/fileadmin/downloads/deliverables_2020/Update/2019-03-28_STOREandGO_D2.3_UST_accepted.pdf"
OPERATIONS = "https://www.erig.eu/wp-content/uploads/2023/01/20200713-STOREandGO_D5.9_DVGW_Final_report_on_evaluation_of_technologies_and_processes.pdf"
RATING = "https://onlinelibrary.wiley.com/doi/full/10.1002/cite.202000187"
TUBES = "https://task37.ieabioenergy.com/wp-content/uploads/sites/32/2022/03/6-ZHAW-Switzerland-Baier.pdf#page=19"
TANK = "https://www.ascoco2.com/fileadmin/alte-website/PDF_Download/PDF_Produkte/Produktkatalog/en/ASCO_Product_Catalogue.pdf#page=36"
CLIC = "https://clic.psi.ch/datasets/sabatier-reaction-methanation-unit-construction/versions/1.0.1/"

SCOPE = (
    "Initial construction of the catalytic methanation addition at Falkenhagen. "
    "Includes the two reactors, initial catalyst, new on-site CO₂ receiving and "
    "process compression equipment, gas drying, cooling and heat recovery, "
    "controls and associated site works. Existing electrolyzers, pipeline compressor "
    "and injection infrastructure, upstream feed production, and operation and retirement "
    "are outside the scope."
)
CARBON = "steel, low-alloyed, hot rolled"
STAINLESS = "steel, chromium steel 18/8, hot rolled"
WORKING = {
    CARBON: "metal working, average for steel product manufacturing",
    STAINLESS: "metal working, average for chromium steel product manufacturing",
}


def shell_mass(diameter, length, wall):
    """Screening material estimate for a cylinder with two elliptical heads."""
    area = math.pi * (diameter * length + 0.69 * diameter**2)
    return area * wall * 8_000 * 1.25


def pipe_mass(length, outside_diameter, wall):
    return length * math.pi * (outside_diameter - wall) * wall * 7_850


def main():
    rows = []

    def add(stage, component, amount, product, evidence, location="GLO", unit="kilogram", factor=1):
        rows.append((stage, component, amount, unit, factor, f"market for {product}", product, location, unit, evidence))
        if product in WORKING:
            service = WORKING[product]
            rows.append((stage, component + " fabrication", amount, "kilogram", factor,
                         f"market for {service}", service, "GLO", "kilogram",
                         "Generic forming and fabrication for the steel reported above."))

    methane_hhv_power = 0.576
    methane_lhv, methane_hhv = 35.8, 39.8
    output_mw = methane_hhv_power * methane_lhv / methane_hhv
    co2_flow, hydrogen_flow = 52.5, 210

    tubes, core_diameter, core_length = 181, 0.081, 0.4
    tube_outer_diameter, tube_wall = 0.087, 0.003
    first_stage_diameter = 1.55
    tube_sheet_net_area = math.pi / 4 * (first_stage_diameter**2 - tubes * tube_outer_diameter**2)
    tube_sheet_mass = 2 * 0.04 * tube_sheet_net_area * 8_000
    core_volume = tubes * math.pi * core_diameter**2 / 4 * core_length
    channel_pitch = 0.0254 / math.sqrt(200)
    solid_fraction = 1 - (1 - 0.00005 / channel_pitch)**2
    monolith_mass = core_volume * solid_fraction * 8_000
    add("Reactors", "Honeycomb reactor shell and heads", shell_mass(first_stage_diameter, 2.2, 0.018), STAINLESS,
        "Commissioning Fig. 5-6 and a tube layout estimate. Assume 1.55 m shell diameter, 2.2 m straight length and an 18 mm wall.")
    add("Reactors", "Two perforated tube sheets", tube_sheet_mass, STAINLESS,
        "Estimate using the 181-tube layout and two 40 mm plates, with tube openings subtracted.")
    add("Reactors", "181 reaction tubes", tubes * pipe_mass(core_length, tube_outer_diameter, tube_wall), STAINLESS,
        "ZHAW slide 20 gives 181 tubes and four 100 mm cores per tube. Tube outside diameter and wall are estimates.")
    add("Reactors", "Metal foil honeycomb carriers", monolith_mass, STAINLESS,
        "ZHAW slide 20 gives 200 cells/in² and 81 mm diameter. Assume 50 µm foil and use stainless steel as the alloy proxy.")

    polishing_bed_m3 = (co2_flow + hydrogen_flow) * 0.97 * (1 / 500 - 1 / 732)
    add("Reactors", "Polishing reactor shell and heads", shell_mass(0.9, 1.8, 0.012), STAINLESS,
        "Second cooled tube reactor in commissioning §2. Screening geometry of 0.9 m diameter, 1.8 m length and a 12 mm wall.")
    add("Reactors", "Polishing tubes and plates", 350, STAINLESS,
        "Screening allowance for the second tube bundle, plates and supports. No reported equipment weight.")
    catalyst = (
        ("Initial honeycomb catalyst coating", 4 * core_volume / channel_pitch * 0.080,
         "Estimate an 80 g/m² dry washcoat on the nominal square-channel area."),
        ("Initial polishing catalyst pellets", polishing_bed_m3 * 900,
         "Use the difference between the total and honeycomb catalyst volumes at 97% load. Assume 900 kg/m³ bulk pellet density."),
    )
    for label, mass, basis in catalyst:
        add("Initial catalyst", label, mass, "nickel, class 1", basis + " Assume 20% nickel by mass.", factor=0.20)
        add("Initial catalyst", label, mass, "aluminium oxide, non-metallurgical", basis + " Assume 80% alumina support.", "RoW", factor=0.80)

    # Interpolate empty tank mass between two commercially specified vertical CO₂ vessels.
    tank_mass = 7_800 + (28_000 - 22_550) * (9_500 - 7_800) / (29_500 - 22_550)
    insulation_mass = math.pi * 2.4 * (8.3 + 2.4 / 2) * 0.10 * 40
    fittings_mass = 0.04 * tank_mass
    add("CO₂ receiving", "28 t liquid CO₂ tank body", tank_mass - insulation_mass - fittings_mass, CARBON,
        "Commissioning §2 reports 28 t capacity. Interpolate the empty ASCO 23 t and 30 t carbon steel tanks by CO₂ capacity.")
    add("CO₂ receiving", "Tank insulation", insulation_mass, "polyurethane, rigid foam",
        "ASCO tank uses PU. Estimate 100 mm insulation at 40 kg/m³ over the nominal vessel area.", "RER")
    add("CO₂ receiving", "Tank fittings and refrigeration coil", fittings_mass, STAINLESS,
        "ASCO lists stainless piping and valves. Allocate 4% of the empty assembly mass to these components.")
    add("CO₂ receiving", "CO₂ evaporator and skid", 650, STAINLESS,
        "Commissioning Fig. 5-4 shows a separate evaporator. Screening mass for the process vessel and attachments.")

    for label, count, diameter, length, wall in (
        ("Feed buffer", 1, 0.55, 1.4, 0.008),
        ("Process condensate separators", 2, 0.5, 1.4, 0.008),
        ("Condensate flash vessel", 1, 0.5, 1.2, 0.008),
        ("Parallel product drying vessels", 2, 0.5, 1.65, 0.008),
        ("Closed flare and casing", 1, 0.6, 5, 0.005),
    ):
        add("Gas treatment", label, count * shell_mass(diameter, length, wall), STAINLESS,
            f"Commissioning §§2 and 5 identify {count} item(s). Dimensions of {diameter} m × {length} m and {wall * 1000:g} mm wall are screening estimates.")
    for label, mass in (("Two feed/product recuperators", 600), ("Oil-water heat exchanger", 350),
                        ("Two glycol chillers", 360), ("Two gas preheaters", 200), ("Two air coolers", 240)):
        add("Thermal equipment", label, mass, STAINLESS,
            "Equipment count follows commissioning §2. The mass is a screening estimate for the equipment group.", factor=0.70)
        add("Thermal equipment", label, mass, CARBON, "Estimate the assembly frames and supports as carbon steel.", factor=0.30)

    # Table 4-2 reports 0.8 kWh/Nm³ for methanation auxiliaries. The compressor
    # power share and kg/kW coefficient are screening assumptions.
    compressor_power_kw = 0.8 * (co2_flow * 0.99) * 0.55
    compressor_mass = compressor_power_kw * 30
    for product, fraction in ((CARBON, 0.80), (STAINLESS, 0.12), ("copper, cathode", 0.08)):
        add("Rotating equipment", "New feed and recycle compressor with motor", compressor_mass, product,
            "Assume compression uses 55% of the measured near-full-load electrical demand and 30 kg/kW for the installed assembly.", factor=fraction)
        add("Rotating equipment", "Circulation and process water pumps", 240, product,
            "Commissioning §2 shows heat transfer and process-water pumps. Estimate 240 kg in aggregate, including motors.", factor=fraction)

    process_piping = 1.2 * sum(pipe_mass(length, diameter, wall) for length, diameter, wall in
                               ((100, 0.0603, 0.003), (45, 0.0889, 0.003), (25, 0.1143, 0.003)))
    add("Site installation", "New process and heat recovery piping", process_piping, STAINLESS,
        "Piping allowance for DN 50, 80 and 100 within the new process area. Estimated lengths and 20% fittings.", factor=0.6)
    add("Site installation", "New process and heat recovery piping", process_piping, CARBON,
        "The remaining utility piping is represented by low-alloy steel.", factor=0.4)
    add("Site installation", "H₂ and methane tie-in spools", 1.2 * pipe_mass(80, 0.0603, 0.004), CARBON,
        "Commissioning Fig. 5-7 shows the new tie-in trench. Assume two 40 m lines and 20% fittings.")
    add("Site installation", "Walkways, stairs, and outdoor support steel", 2_400, CARBON,
        "Screening mass for the walkways and supports visible in commissioning Figs. 5-6 and 5-8.")
    add("Site installation", "Controls and instruments", 55, "electronics, for control units",
        "Allowance for new process control and gas measurement. Existing plant general control room is outside scope.")
    add("Site installation", "Process cabling", 340, "cable, unspecified",
        "Screening amount for the new equipment, controls and instruments.")

    floor_area = (12 + 6 + 6) * 2.44
    container_tare = 3_550 + 2 * 2_250
    floor_mass = floor_area * 0.028 * 650
    add("Enclosures", "Three new process/control module shells", container_tare - floor_mass, CARBON,
        "Commissioning Figs. 5-2 to 5-4 show the new modules. Use one 40 ft and two 20 ft container tare proxies for bare shells.")
    add("Enclosures", "Module floors", floor_area * 0.028, "plywood",
        "Assume a 28 mm plywood floor within the container tare.", "RER", "cubic meter")
    foundation_m3 = (12 + 6 + 6) * 3 * 0.25 + 3 * 3 * 0.55 + 4 * 3 * 0.35 + 2 * 2 * 0.35
    add("Site installation", "New foundations", foundation_m3, "concrete, normal strength",
        "Commissioning Figs. 5-1 to 5-5 show new pads. Estimate using module, tank, reactor and flare footprints, with 0.25–0.55 m thicknesses.", "CH", "cubic meter")
    add("Site installation", "New foundation reinforcement", foundation_m3 * 90, "reinforcing steel",
        "Assume 90 kg of reinforcement per m³ of placed concrete.")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location",
                         "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-falkenhagen-methanation", activity="catalytic methanation unit construction, falkenhagen",
        product="catalytic methanation unit, falkenhagen", location="CH", code="falkenhagen-initial-methanation",
        source=f"STORE&GO project commissioning and evaluation, Falkenhagen. {COMMISSIONING}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    stainless_exchanges = [(row["stage"], amount) for row, amount in zip(ledger, amounts, strict=True)
                           if row["product"] == STAINLESS]
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference output", "The measured maximum is 576 kW HHV SNG. Convert using 35.8/39.8 for methane LHV/HHV. Check against the 52.5 Nm³/h CO₂ feed at >99% conversion."),
            ("Inventory basis", "Project records identify the equipment and some dimensions. Dry mass estimates, alloy grades, civil quantities and the first catalyst loading are screening proxies."),
            ("Site-specific CO₂ supply", "The 28 t CO₂ vessel and evaporator were installed for methanation. The empty tank mass is estimated from two comparable ASCO tanks. Nearby CO₂ production and liquefaction are outside the inventory."),
            ("Existing infrastructure", "The source used existing electrolyzers, shared high-pressure pipeline compressor and injection station. Count only the process-side compressor and new tie-in materials."),
            ("CLIC cross-check", "CLIC gives 5,940 kg stainless steel and 660 kg HDPE for an unscaled Sabatier materials package. Compare the order of magnitude and the different material scopes. The CLIC record leaves rated output unspecified and does not establish a per-MW comparison."),
            ("Coverage", "No quantified site construction energy, working fluids, desiccant charges or maintenance are added. The GWP fingerprint is for the construction proxy."),
        ),
        "Sources": (
            ("STORE&GO D2.3 commissioning", COMMISSIONING),
            ("Commissioning PDF SHA-256", "628d483ceaebac2ad2bfbf35a71a278f17bc042d0174415774ccb69e7d20a9a4"),
            ("STORE&GO D5.9 operating evaluation", OPERATIONS),
            ("Operations PDF SHA-256", "0dc1c20c365d7d514286feb44064e15ee7607120cd77f5232ad5d2154ba55434"),
            ("Schlautmann et al. (2021), observed rating and gas space velocities", RATING),
            ("ZHAW equipment dimensions, slide 20", TUBES),
            ("Analogous metal substrate foil thickness", "https://patents.google.com/patent/US5665669A/en"),
            ("Analogous nickel catalyst and pellet density", "https://www.reiner-lemoine-stiftung.de/en/pdf/dissertationen/Dissertation-Steffi_Theurich_Born_Matthischke.pdf#page=47"),
            ("ASCO vertical CO₂ vessels", TANK),
            ("Container tare references", "https://www.sogeco.com/en/containers/shipping-containers/40ft-high-cube-dry-container"),
            ("20 ft tare reference", "https://www.dhl.com/us-en/home/global-forwarding/freight-forwarding-education-center/cargo-container-sizes-and-types.html"),
            ("CLIC Sabatier materials benchmark", CLIC),
        ),
        "Quantity checks": (
            ("Measured maximum SNG output, MW HHV", methane_hhv_power),
            ("Converted SNG output, MW LHV", output_mw),
            ("Nominal CO₂ inlet, Nm³/h", co2_flow),
            ("Nominal H₂ inlet, Nm³/h", hydrogen_flow),
            ("Methane output from 99% CO₂ conversion, MW LHV", co2_flow * 0.99 * methane_lhv / 3600),
            ("Honeycomb tubes", tubes),
            ("Honeycomb material envelope, m³", core_volume),
            ("Estimated polishing bed, m³", polishing_bed_m3),
            ("Estimated empty CO₂ tank mass, kg", tank_mass),
            ("New concrete foundations, m³", foundation_m3),
            ("Reactor stainless, kg", math.fsum(amount for stage, amount in stainless_exchanges if stage == "Reactors")),
            ("Whole build stainless, kg", math.fsum(amount for _, amount in stainless_exchanges)),
            ("CLIC reference package stainless, kg", 5_940),
            ("Distinct scenario suppliers", suppliers),
        ),
        "Licence": (("Use", "Internal SWEET-SURE screening inventory based on public project records and a licensed ecoinvent 3.12 cutoff background."),),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 60
        sheet.column_dimensions["B"].width = 114
    path = DIRECTORY / "falkenhagen_methanation_0_518_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
