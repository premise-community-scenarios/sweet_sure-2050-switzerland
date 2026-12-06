"""Estimate and allocate the first construction of the Tijmensen poplar FT plant."""

import csv
from math import fsum, pi, sqrt

from build_falkenhagen_methanation import CARBON, STAINLESS, WORKING, pipe_mass, shell_mass
from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "poplar_ft_diesel"
DESIGN = "https://dspace.library.uu.nl/bitstream/handle/1874/1577/full.pdf"
SIZING = "https://doi.org/10.1002/ente.202301534"
NREL = "https://www.osti.gov/servlets/purl/994017"
RENEW = "https://esu-services.ch/fileadmin/download/jungbluth-2007-Del_5-2-7_07-07-30_ESU.pdf"
ALUMINA = "aluminium oxide, non-metallurgical"
SCOPE = (
    "Diesel share of the first construction of the poplar IGT-R design with conventional cold gas "
    "cleaning, FT recycle and hydrocracking. Includes wood handling, oxygen supply, pressurised "
    "gasification, syngas treatment, synthesis, initial catalysts, fuel finishing and diesel storage. "
    "Energy allocation includes net electricity for shared assets. Dedicated power generation and "
    "other product storage are outside the diesel bundle. No operation, replacement or CCS equipment."
)


def main():
    raw_liquids_mw, power_mw, liquid_energy_yield = 150.7, 24.4, 0.98
    slate = {"Diesel": (0.60, 44.0), "Kerosene": (0.25, 43.2), "Naphtha": (0.15, 43.7)}
    liquid_lhv = fsum(weight * lhv for weight, lhv in slate.values())
    liquid_power = raw_liquids_mw * liquid_energy_yield
    products = {name: liquid_power * weight * lhv / liquid_lhv for name, (weight, lhv) in slate.items()}
    diesel_mw = products["Diesel"]
    allocation = {"shared": diesel_mw / (liquid_power + power_mw),
                  "liquids": diesel_mw / liquid_power, "diesel": 1.0}
    rows = []

    def add(stage, component, amount, product, evidence, scope="shared", location="GLO", unit="kilogram"):
        note = f"{evidence} Allocation basis: {scope}."
        rows.append((stage, component, amount, unit, allocation[scope], f"market for {product}", product, location, unit, note))

    def steel(stage, component, amount, product, evidence, scope="shared"):
        add(stage, component, amount, product, evidence, scope)
        add(stage, component + " fabrication", amount, WORKING[product], "Generic forming and fabrication.", scope)

    dry_wood_t_h = 80
    wet_wood_t_h = dry_wood_t_h / (1 - 0.30)
    water_evaporated_t_h = wet_wood_t_h - dry_wood_t_h / (1 - 0.15)
    steel("Feed handling", "Wood receiving, screen, mill, conveyors and bins", 150_000, CARBON,
          "Screening installed weight for the Table 11 wood handling train at 114.3 t/h of wet wood.")
    steel("Feed handling", "Steam dryer shells and handling", 2 * shell_mass(4, 12, 0.012) + 35_000, CARBON,
          "Table 7 specifies steam drying. Estimate two 4 m by 12 m dryers with 12 mm shells and 35 t total for internals and handling.")
    steel("Feed handling", "Pressurisation lock hoppers and discharge screws", 2 * shell_mass(2.5, 5, 0.035) + 24_000, CARBON,
          "Pressure-feed equipment follows the IGT configuration. Estimate two 2.5 m by 5 m hoppers and their screws.")

    raw_syngas_m3_s = dry_wood_t_h * 82 * 8.314 * 1_255 / 3_400 / 3_600
    riser_bore = sqrt(4 * raw_syngas_m3_s / (pi * 1.5))
    gasifier_bore, gasifier_height = riser_bore + 2 * 0.20, 24
    steel("Gasification", "Pressurised gasifier shell and heads", shell_mass(gasifier_bore, gasifier_height, 0.075), CARBON,
          "Table 4 gives 82 kmol of wet gas per dry tonne at 34 bar and 1,255 K. Use 1.5 m/s as a screening superficial velocity, then add space for 200 mm refractory. Assume 24 m barrel and 75 mm steel wall.")
    refractory = pi * (gasifier_bore**2 - riser_bore**2) / 4 * gasifier_height * 2_400
    add("Gasification", "Gasifier refractory lining", refractory, "refractory, high aluminium oxide, packed",
        "Estimate 200 mm refractory at 2,400 kg/m³ along the gasifier barrel.")
    steel("Gasification", "Hot cyclones, solids recycle and ash handling", 116_000, CARBON,
          "Table 11 identifies cyclones. Allow for two refractory-lined cyclones, connected hot-gas ducts and solids machinery.")
    for stage, label, count, diameter, length, wall, product in (
        ("Air separation", "Oxygen and nitrogen separation columns", 2, 3, 24, 0.018, CARBON),
        ("Gas treatment", "Primary quench and wet scrubber towers", 2, 3.1, 14, 0.036, STAINLESS),
        ("Gas treatment", "Amine absorber and regenerator", 2, 3.0, 21, 0.030, STAINLESS),
        ("Gas treatment", "Autothermal reformer", 1, 3.2, 13, 0.075, CARBON),
        ("Gas treatment", "External water-gas shift vessel", 1, 3, 10, 0.050, CARBON),
        ("Synthesis", "Product knock-out and water separation", 2, 2.8, 9, 0.043, CARBON),
    ):
        steel(stage, label, count * shell_mass(diameter, length, wall), product,
              f"Equipment follows Tijmensen Tables 5, 7 and 11 and related NREL lists. Estimate {count} vessel(s) of {diameter:g} m diameter by {length:g} m with {wall*1000:g} mm walls.")
    add("Air separation", "Cryogenic cold-box aluminium exchangers and internals", 42_000,
        "aluminium, wrought alloy", "Screening cold-box assembly for roughly 24 t/h of gasifier oxygen plus reformer demand.")
    steel("Gas treatment", "Bag filters, quench package and process heat recovery", 360_000, CARBON,
          "Screening group mass for cold-gas cleanup, gas cooling, shared heat-recovery boilers, steam headers and cooling auxiliaries. Excludes turbine-generator hardware.")
    steel("Gas treatment", "Two zinc oxide guard vessels", 2 * 2_300, CARBON,
          "Tijmensen Table 11 footnote estimates 2,300 kg steel per 3 m³ guard vessel.")
    add("Initial media", "First zinc oxide charge", 2 * 3 * 1_100, "zinc oxide",
        "Use the two 3 m³ beds from Table 11 and 1,100 kg/m³ effective packed density.")
    reformer_catalyst_kg = 12 * 1_100
    add("Initial media", "Nickel in first autothermal reformer charge", 0.15 * reformer_catalyst_kg, "nickel, class 1",
        "Screening first charge of 12 m³ at 1,100 kg/m³ and 15 wt% Ni on alumina.")
    add("Initial media", "Alumina in first autothermal reformer charge", 0.85 * reformer_catalyst_kg, ALUMINA,
        "Use the balance of the screening reforming catalyst charge as alumina.", location="IAI Area, Western and Central Europe")

    # The Bechtel analogue is close to the design's 40% single-pass conversion.
    # Scale its listed tube hardware and charge by hourly hydrocarbon-carbon throughput.
    carbon_output_t_h = raw_liquids_mw * 3_600 / liquid_lhv / 1_000 / 1.17
    ft_scale = carbon_output_t_h / (84_200 / 8_000)
    tube_outer_diameter, tube_wall, tube_length, tubes = 0.039, 0.0025, 13.6, 9_602
    ft_shell = shell_mass(4.8, 15.5, 0.075)
    tube_sheets_area = pi * (4.8**2 - tubes * tube_outer_diameter**2) / 4
    steel("Synthesis", "Fixed-bed FT shell and heads", ft_shell * ft_scale, CARBON,
          "Kern and Jess Table 7 reports a 4.8 m Bechtel reactor. Estimate shell length 15.5 m and wall 75 mm for the 40 bar Tijmensen case. Scale by the ratio of hourly carbon output.")
    steel("Synthesis", "FT catalyst tubes and tube sheets",
          (tubes * pipe_mass(tube_length, tube_outer_diameter, tube_wall) + 2 * tube_sheets_area * 0.14 * 8_000) * ft_scale,
          STAINLESS, "Use 9,602 tubes of 34 mm bore and 13.6 m length from Kern and Jess Table 7. Assume 2.5 mm tube walls and two 140 mm tube sheets. Scale by carbon output.")
    ft_catalyst_kg = 94_000 * ft_scale
    add("Initial media", "Cobalt in first FT catalyst charge", 0.20 * ft_catalyst_kg, "cobalt",
        "Kern and Jess Table 7 gives 94 t first charge for the Bechtel analogue. Use a supported 20 wt% Co catalyst proxy. No promoter inventory is established.")
    add("Initial media", "Alumina in first FT catalyst charge", 0.80 * ft_catalyst_kg, ALUMINA,
        "Assign the remaining first FT catalyst charge to an alumina support.", location="IAI Area, Western and Central Europe")
    for material, fraction in ((CARBON, 0.85), (STAINLESS, 0.10), ("copper, cathode", 0.05)):
        add("Shared utilities", "Air, syngas and recycle compressors and large pump packages",
            185_000 * fraction, material,
            "Estimate full installed mass of rotating equipment from the required compression, steam and circulation stages. Use a screening material split.")

    steel("Fuel finishing", "Wax hydrocracker, separation and fractionation equipment",
          shell_mass(2.8, 12, 0.075) + shell_mass(4.1, 27, 0.025) + 58_000, CARBON,
          "Tijmensen §4.2 includes the hydrocracker. Use a screening pressure vessel, fractionation column and lower-temperature separation equipment.", "liquids")
    steel("Fuel finishing", "Product finishing heat exchange and associated piping", 118_000, STAINLESS,
          "Estimate the shared finishing train, including heat exchange, wax recycle and product transfer hardware.", "liquids")
    hydro_catalyst = raw_liquids_mw * 3_600 / liquid_lhv / 800 * 700
    for product, fraction, location in (("nickel, class 1", 0.03, "GLO"), ("molybdenum", 0.12, "GLO"),
                                        (ALUMINA, 0.85, "IAI Area, Western and Central Europe")):
        add("Initial media", "First wax hydrocracking catalyst charge", hydro_catalyst * fraction, product,
            "Use a NiMo supported catalyst analogue. Assume 800 kg/m³ liquid density, 1 h⁻¹ liquid hourly space velocity and 700 kg/m³ packed density. Ni and Mo shares are screening values.",
            "liquids", location)

    diesel_storage_m3 = diesel_mw / slate["Diesel"][1] * 30 * 24 * 3_600 / 780
    tank_height = 14
    tank_diameter = sqrt(4 * diesel_storage_m3 / (pi * tank_height * 0.85))
    tank_area = pi * (tank_diameter * tank_height + tank_diameter**2 / 2)
    steel("Diesel storage", "Dedicated finished diesel tank and fittings", tank_area * 0.011 * 7_850 * 1.15, CARBON,
          "Use NREL's 30-day diesel storage period, 780 kg/m³ density, an 85% fill fraction and assumed 14 m height. Use 11 mm effective plate and 15% for fittings.", "diesel")
    for scope, component, volume in (
        ("shared", "Wood handling and process-area foundations and pads", 4_200),
        ("liquids", "Fuel upgrading area foundations", 670),
        ("diesel", "Diesel pad and containment", 480),
    ):
        add("Site works", component, volume, "concrete, normal strength", "Screening placed volumes for equipment support and containment.",
            scope, "CH", "cubic meter")
        add("Site works", component + " reinforcement", volume * 100, "reinforcing steel",
            "Assume 100 kg reinforcement per m³ concrete.", scope)
    tower_and_access = 12_000 * 35
    steel("Site works", "Access platforms, process framing and dedicated building steel", tower_and_access, CARBON,
          "Estimate 12,000 m² of served process area at 35 kg/m² installed structural steel.")
    for product, label, length, diameter, wall in (
        (CARBON, "Utility and steam lines", 4_200, 0.273, 0.008),
        (STAINLESS, "Wetted syngas and recycle pipework", 2_600, 0.219, 0.007),
    ):
        steel("Site works", label, 1.25 * pipe_mass(length, diameter, wall), product,
              f"Screening length {length:,} m with {diameter:g} m effective diameter and {wall*1000:g} mm walls. Add 25% for fittings.")
    add("Site works", "Process insulation", 68_000, "stone wool, packed", "Allowance for hot vessels and piping.")
    add("Site works", "Power and control cabling", 46_000, "cable, unspecified", "Allowance for dedicated distribution and process signals.")
    add("Site works", "Process instrumentation and control units", 3_000, "electronics, for control units", "Allowance for dedicated monitoring and control.")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-poplar-ft-diesel", activity="wood fischer-tropsch plant construction, diesel share",
        product="wood fischer-tropsch plant, diesel share", location="CH", code="poplar-igt-r-diesel-energy-share",
        source=f"Tijmensen et al. design, Tables 2, 4, 7, 8 and 11. {DESIGN}#page=136", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference case", "Use the IGT-R full-conversion case with conventional gas cleaning and chain-growth probability 0.85. Table 8 gives 150.7 MW of raw FT liquids and 24.4 MW of net electricity."),
            ("Finished diesel", "Apply the reported 98% hydrocracking energy yield to the raw liquid output. Convert the gas-oil-mode 60/25/15 mass split into an energy split using representative diesel, kerosene and naphtha LHVs. The power export is retained as a design estimate from the pre-upgrading balance."),
            ("Allocation", "Assign diesel its energy share of finished liquids and net electricity for the shared process equipment. Assign its liquid-only energy share of hydrocracking and fractionation equipment. Use the full initial diesel tank. Dedicated export-power equipment and other fuel tanks are omitted from the diesel bundle."),
            ("STEM heat sensitivity", "For the December baselines where this route has material generation after 2025, STEM reports 0.39 PJ of heat per PJ of diesel. Replacing the design's 24.4 MW electricity export with heat at that ratio gives the separate sensitivity below. The workbook uses the published design's allocation and contains no dedicated district heat hardware."),
            ("Data quality", "The source provides a process model and equipment duties but no installed materials schedule. Use equipment analogues and screening geometry or group allowances. The first FT, reforming and hydrocracking catalysts and zinc media are estimated. Shift catalyst, trace promoters and initial process solvent amounts are unquantified. The ledger shows the quantities before allocation and the fraction applied to each input."),
        ),
        "Sources": (
            ("Tijmensen et al. (2002), original paper", "https://doi.org/10.1016/S0961-9534(02)00037-5"),
            ("Tijmensen Table 8 reproduced in Hamelinck's thesis", DESIGN + "#page=136"),
            ("Hydrocracking mass split, Table 2", DESIGN + "#page=127"),
            ("Hydrocracking energy yield, section 4.2", DESIGN + "#page=140"),
            ("Kern and Jess (2024), Table 7 fixed-bed equipment and catalyst charge", SIZING),
            ("NREL comparable biomass-to-liquids equipment lists, Tables B-4–B-6", NREL + "#page=75"),
            ("RENEW product heating values and auxiliary materials context", RENEW + "#page=51"),
            ("US DOE representative kerosene-range heating value", "https://www.energy.gov/sites/default/files/2023-05/beto-24-project-peer-review-dma-apr-2023-newes_0.pdf#page=8"),
            ("Supported 20 wt% cobalt–alumina catalyst analogue", "https://doi.org/10.1016/j.cej.2025.166359"),
            ("NiMo catalyst route for wax hydrocracking", "https://doi.org/10.1021/ef050085v"),
        ),
        "Quantity checks": (
            ("Biomass input, MW LHV", dry_wood_t_h * 16.5 / 3.6),
            ("Wet biomass intake, t/h", wet_wood_t_h),
            ("Drying water removal, t/h", water_evaporated_t_h),
            ("Raw FT liquids, MW LHV", raw_liquids_mw),
            ("Finished liquids, MW LHV", liquid_power),
            *((f"{name} output, MW LHV", output) for name, output in products.items()),
            ("Net electricity, MW", power_mw),
            ("Diesel fraction of shared construction", allocation["shared"]),
            ("Diesel fraction of shared finishing", allocation["liquids"]),
            ("Alternative shared fraction with 0.39 MJ heat/MJ diesel and no export power", diesel_mw / (liquid_power + 0.39 * diesel_mw)),
            ("Biomass reference plants per GW diesel output", 1_000 / diesel_mw),
            ("Diesel tank working volume, m³", diesel_storage_m3),
            ("Unallocated first FT catalyst charge, kg", ft_catalyst_kg),
            ("Allocated FT cobalt in first charge, kg", 0.20 * ft_catalyst_kg * allocation["shared"]),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 56
        sheet.column_dimensions["B"].width = 112
    path = DIRECTORY / "poplar_ft_diesel_89_11_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
