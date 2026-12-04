"""Build a 2 MWe industrial PEM CHP construction proxy from DEMCOPEM and HTWOL."""

import csv
from hashlib import sha256
from math import fsum

import bw2data as bd
from openpyxl import load_workbook

from construction_inventory import append_source_ledger, inventory_from_ledger
from hydrogen_pem_inventory import (
    BACKGROUND, PROJECT, STAINLESS, WORK_CHROMIUM, expand_equipment, market, matrix_row, stack_inventory,
)
from map_construction import RUN

DIRECTORY = RUN / "industrial_hydrogen_pem"
HTWOL = RUN / "district_hydrogen_pem/source"
NAME = "industrial hydrogen pem fuel cell chp construction, 2 mwe"
PRODUCT = "industrial hydrogen pem fuel cell chp, 2 mwe"
SOURCE = "DEMCOPEM-2MW final report and HTWOL v0.3 (10.5281/zenodo.18936160)"
REPORT_URL = "https://cordis.europa.eu/docs/results/621/621256/final1-final-publishable-summary-v6.pdf"
PILOT_URL = "https://juser.fz-juelich.de/record/135709/files/ST2_pp_4_Verhage_rev0426.pdf"
PLATE_URL = "https://www.nedstack.com/services/bipolar-plate-sealing-manufacturing"
SCOPE = (
    "First installation of a 2 MWe net-equivalent industrial hydrogen PEM CHP. "
    "Includes installed stacks, electrical conversion, gas conditioning vessels, "
    "circulation, four heat-exchanger duties and on-site enclosure and foundations. "
    "Excludes spare stacks, retirement, hydrogen production and delivery, "
    "site-specific scrubbing internals, and the host plant's cooling and heat distribution networks."
)


def build_workbook():
    with (HTWOL / "stem-htwol-si2.xlsx").open("rb") as stream:
        si2 = load_workbook(stream, data_only=True)
    preset = [r[0].value for r in si2["Pre-set - FuelCell"]["C1:C63"]]
    if preset[:2] != ["PEMFC", "Current Performance 2025"]:
        raise ValueError("Expected the HTWOL 2025 stationary PEMFC preset.")
    equipment = si2["BoP Background"]
    densities = matrix_row(HTWOL / "stem-htwol-materials.csv", "density")

    # Use the final report's Table 2 load point to size the approved net-equivalent
    # reference package. Retain the installed architecture from the project reports.
    net_kw = 2000
    reference_net_kw = 1450
    scale = net_kw / reference_net_kw
    gross_kw = 1653 * scale
    hydrogen_flow = 972 * 0.08988 * scale  # Normal cubic metres at 0 °C to kg.
    hydrogen_lhv_kw = hydrogen_flow * 33.33
    stack_count, cells_per_stack, inverter_count = 336, 75, 6
    cell_count = stack_count * cells_per_stack
    area = cell_count * .02
    recoverable_heat = 735 * scale
    recoverable_water = 534 * scale
    exhaust_condensation = recoverable_water * 2350 / 3600
    cooling_heat = .43 * hydrogen_lhv_kw - recoverable_heat - exhaust_condensation

    rows = []

    def add(stage, label, amount, unit, factor, supplier, decision):
        name, product, location, target_unit = supplier
        rows.append((stage, label, amount, unit, factor, name, product, location, target_unit, decision))

    stack = stack_inventory(add, preset, si2["Material Background"], densities,
                            area, stack_count, cell_count, graphite_plates=True)

    bd.projects.set_current(PROJECT, writable=False)

    def equipment_input(label, size, count, name, location, ref_size, ref_unit, exponent_row, evidence):
        exponent = equipment[f"E{exponent_row}"].value
        factor = count * (size / count / ref_size) ** exponent
        expand_equipment(
            add, rows, label, name, location, factor,
            f"{evidence} {count} modeled unit(s), total size {size:.6g} {ref_unit}. "
            f"SI2 BoP exponent {exponent} applied per unit to the {ref_size:g} {ref_unit} reference.",
        )
        return factor

    for label, share in (("Hydrogen recirculation blower", .0119), ("Air supply blower", .0143)):
        equipment_input(label, hydrogen_lhv_kw * share, 1,
                        "air compressor production, screw-type compressor, 4kW", "RER", 4, "kW", 12,
                        "DEMCOPEM Fig. 10 electrical power. Screw-compressor manufacture is a mass proxy.")
    for label, share in (("Coolant pump", .0065), ("Water-loop pump", .0014)):
        equipment_input(label, hydrogen_lhv_kw * share, 1,
                        "pump production, 40W", "RoW", .04, "kW", 31,
                        "DEMCOPEM Fig. 10 electrical power. HTWOL power scaling from the reference circulation pump.")
    inverter_factor = equipment_input(
        "DC/AC power conversion", inverter_count * 360, inverter_count,
        "inverter production, 500kW", "RER", 500, "kW", 5,
        "Six separately rated 360 kW inverters in the final report. "
        "The available PV inverter is a construction proxy with oil and power electronics.",
    )
    vessel_volume = preset[46] * hydrogen_flow
    equipment_input("Humidifier, H2 scrubber and water recovery vessel shells", vessel_volume, 4,
                    "expansion vessel production, 80l", "CH", .08, "m³", 43,
                    "Aggregate HTWOL vessel capacity split equally across two humidifiers, a scrubber and a recovery vessel. "
                    "This is a shell materials estimate. Packing, internals and site-specific scrubber media are unquantified.")
    housing_volume = preset[51] * hydrogen_flow
    housing_factor = equipment_input(
        "On-site equipment housing", housing_volume, 1,
        "intermodal shipping container production, 20-foot", "GLO", 33, "m³", 62,
        "HTWOL enclosure volume proxy for the plant. The equivalent quantity does not specify the as-built container count.",
    )
    add("Balance of plant", "Equipment housing foundations", housing_factor, "equivalent 20-foot container",
        2.3, market("concrete, 37MPa", "CH", "cubic meter"), "HTWOL SI2 concrete allowance per reference container.")
    for label, preset_column, exponent_row, input_row, supplier in (
        ("Site piping", 48, 55, 57, STAINLESS),
        ("Site piping fabrication", 48, 55, 58, WORK_CHROMIUM),
        ("Control electronics", 49, 37, 39, market("electronics, for control units")),
    ):
        size = preset[preset_column] * hydrogen_flow
        exponent = equipment[f"E{exponent_row}"].value
        add("Balance of plant", label, size, "HTWOL sizing units",
            equipment[f"C{input_row}"].value * size ** (exponent - 1), supplier,
            f"HTWOL at the plant hydrogen flow. SI2 BoP Background row {input_row}, exponent {exponent}.")

    # Convert duties into areas with screening heat-transfer assumptions. HX1
    # reuses heat internally and is accounted for separately from external heat.
    heat_exchangers = (
        ("HX1, humidifier loop", .10 * recoverable_heat, 800, 15,
         "Internal duty assumed at 10% of HX2 pending a published humidifier heat balance."),
        ("HX2, useful heat recovery", recoverable_heat, 1000, 15,
         "Table 2 modeled recoverable duty scaled with net electric output."),
        ("HX3, remaining cooling", cooling_heat, 1000, 20,
         "Fig. 10 rejected heat less the useful heat and estimated exhaust condensation."),
        ("HX4, exhaust condenser", exhaust_condensation, 100, 20,
         "Table 2 demineralised water flow used for estimated latent duty, at 2,350 kJ/kg."),
    )
    hx_checks = []
    for label, duty, coefficient, temperature, evidence in heat_exchangers:
        exchange_area = duty * 1000 / (coefficient * temperature)
        exponent = equipment["E24"].value
        mass = equipment["C26"].value * exchange_area ** exponent
        for supplier, ref_row in ((STAINLESS, 26), (WORK_CHROMIUM, 27)):
            add("Balance of plant", label, exchange_area, "m²",
                equipment[f"C{ref_row}"].value * exchange_area ** (exponent - 1), supplier,
                f"{evidence} Estimated U {coefficient} W/m²/K and temperature difference {temperature} K. "
                f"HTWOL SI2 BoP Background mass and scaling, row {ref_row}.")
        hx_checks.extend(((f"{label} duty, kW", duty), (f"{label} area, m²", exchange_area), (f"{label} steel, kg", mass)))

    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, exchange_count = inventory_from_ledger(
        ledger_path, database="stem-industrial-hydrogen-pem", activity=NAME, product=PRODUCT,
        location="CH", code="demcopem-industrial-hydrogen-pem-2-mwe", source=SOURCE, scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)

    checks = (
        ("Reference capacity, kWe net-equivalent", net_kw),
        ("Gross DC design equivalent from Table 2, kW", gross_kw),
        ("Reference plant test point, kWe net", reference_net_kw),
        ("Electrical loss and auxiliaries, kW", gross_kw - net_kw),
        ("Modeled hydrogen sizing flow, kg/h", hydrogen_flow),
        ("Net electrical efficiency on LHV", net_kw / hydrogen_lhv_kw),
        ("First-installation stacks", stack_count),
        ("Cells per stack", cells_per_stack),
        ("Cells installed", cell_count),
        ("Total cell active area, m²", area),
        ("Estimated stack materials, kg", stack["total"]),
        ("Estimated mass per stack, kg", stack["total"] / stack_count),
        ("Comparable Nedstack stack mass interpolated to 75 cells, kg", 26 + (75 - 48) * (39 - 26) / (96 - 48)),
        ("Estimated graphite-polymer plate mass, kg", stack["plate"]),
        ("Estimated direct catalyst platinum, kg", stack["platinum"]),
        ("Inverter count", inverter_count),
        ("AC capacity per inverter, kW", 360),
        ("Equivalent scaling of 500 kW inverter inventories", inverter_factor),
        ("Total assigned external heat duties, kW", fsum((recoverable_heat, exhaust_condensation, cooling_heat))),
        ("Additional internal exchanger duties", 1),
        ("On-site heat exchangers", len(heat_exchangers)),
        ("Bundles per MWe", .5),
        ("Distinct supplier exchanges", exchange_count),
        *hx_checks,
    )
    docs = {
        "Quantity checks": checks,
        "README": (
            ("Scope", SCOPE),
            ("Final project report", REPORT_URL),
            ("Stack count", "Project periodic report plans 336 installed stacks plus 24 spares. The ASME presentation reports 25,200 MEAs plus spares delivered. Use 336 × 75, corroborated by the final report's more than 25,000 cells."),
            ("Periodic report", "https://demcopem-2mw.eu/wp-content/uploads/2018/11/DEMCOPEM-P1-Periodic-Report-Publishable-summary.pdf#page=7"),
            ("ASME presentation", "https://demcopem-2mw.eu/download/publications/ASME2018_DEMCOPEM_final.pdf#page=9"),
            ("Cell area from predecessor stack family", PILOT_URL),
            ("Manufacturer plate material", PLATE_URL),
            ("Plate mass and chemistry", "Retain HTWOL plate geometry. Assume 1,850 kg/m³ and 80% graphite by mass for the composite. The manufacturer's grade and bill of materials are unavailable."),
            ("Stack mass check", "Nedstack family data sheets report 26 kg for 48 cells and 39 kg for 96 cells. Interpolation is a check on the estimated total, not a component breakdown."),
            ("48-cell data sheet", "https://hyfindr.com/wp-content/uploads/2022/07/PEM-Fuel-Cell-Stack-FCS-7-XXL.pdf"),
            ("96-cell data sheet", "https://hyfindr.com/wp-content/uploads/2022/06/FCS-13-XXL-PEM-Fuel-Cell-Stack.pdf"),
            ("Stack material model and licence", "https://zenodo.org/records/18936160 (HTWOL v0.3, CC BY 4.0). Exact supplier links require licensed ecoinvent."),
            ("Net-equivalent basis", "2 MWe is the approved model reference. The gross, fuel and heat load estimates rescale the report's 1.45 MWe net load point. They are not reported measurements at 2 MWe net."),
            ("Heat recovery", "The final report documents heat available at the plant. Host heat integration is outside this inventory. Estimate material quantities from four separate duties and keep HX1 internal."),
            ("Equipment scope", "Use DEMCOPEM's six inverter groups and operating-point component sizes where reported. Apply HTWOL fabrication scaling and note where the ecoinvent inventory is a proxy. Mixed negative waste/retirement exchanges are omitted from the expanded hardware."),
            ("Background", BACKGROUND),
            ("Ledger SHA-256", sha256(ledger_path.read_bytes()).hexdigest()),
            ("Final report SHA-256", sha256((DIRECTORY / "demcopem_final_summary.pdf").read_bytes()).hexdigest()),
            ("HTWOL SI2 SHA-256", sha256((HTWOL / "stem-htwol-si2.xlsx").read_bytes()).hexdigest()),
            ("HTWOL density table SHA-256", sha256((HTWOL / "stem-htwol-materials.csv").read_bytes()).hexdigest()),
        ),
    }
    for title, data in docs.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
    for sheet in workbook:
        sheet.column_dimensions["A"].width = 44
        sheet.column_dimensions["B"].width = 55 if sheet.title in ("Inventory", "Source ledger") else 110
    path = DIRECTORY / "industrial_hydrogen_pem_2_mwe.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    build_workbook()
