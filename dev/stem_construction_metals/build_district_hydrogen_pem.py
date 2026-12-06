"""Compile first construction of a 100 kWe net hydrogen CHP from HTWOL."""

import csv
import hashlib
from math import ceil, fsum

import bw2data as bd
from openpyxl import load_workbook

from construction_inventory import append_source_ledger, inventory_from_ledger
from hydrogen_pem_inventory import (
    BACKGROUND, PROJECT, STAINLESS, WORK_CHROMIUM, expand_equipment, market, matrix_row, stack_inventory,
)
from map_construction import RUN

DIRECTORY = RUN / "district_hydrogen_pem"
SOURCE = "Magnaval et al. (2026), HTWOL v0.3, DOI 10.5281/zenodo.18936160"
SOURCE_URL = "https://zenodo.org/records/18936160"
CODE_URL = "https://github.com/CIRAIGxHEVS/HTWOL_DEMONSTRATOR/tree/46a4662bc01641f7ca7dccef223f7d6595e4a3d4"
RATING_URL = "https://www.energy.gov/sites/default/files/2017/02/f34/fcto_2016_tco_model_low_temp_pem_fc.pdf"
NAME = "hydrogen pem fuel cell chp construction, 100 kwe net"
PRODUCT = "hydrogen pem fuel cell chp, 100 kwe net"
SCOPE = (
    "First construction of a stationary hydrogen PEM system delivering 100 kWe net. "
    "Includes initial stacks, shared balance of plant, one heat-recovery exchanger "
    "and on-site enclosure/foundation. Operation, district network, hydrogen supply "
    "infrastructure, replacement stacks and system retirement are outside the boundary."
)

def build_workbook():
    sources = DIRECTORY / "source"
    si2 = load_workbook(sources / "stem-htwol-si2.xlsx", read_only=True, data_only=True)
    preset = [r[0].value for r in si2["Pre-set - FuelCell"]["C1:C63"]]
    assert preset[:2] == ["PEMFC", "Current Performance 2025"]
    equipment = si2["BoP Background"]
    mass_inputs = si2["Material Background"]
    densities = matrix_row(sources / "stem-htwol-materials.csv", "density")
    loads = matrix_row(sources / "stem-htwol-bop.csv", "Energy Consumption [kW]")
    sizes_per_flow = dict(zip((
        "Compressor [kW]", "HEX [m2]", "Chiller [kW]", "Rectifier [kW]",
        "Separator [m3]", "Pump [kW]", "Piping [kg]", "Instrumentation [kW]",
        "Tank [kg]", "Container [m3]",
    ), preset[42:52], strict=True))
    target_kw = 100
    average_voltage = preset[52] * (1 - preset[5] / 200)
    flow_per_gross_kw = (1000 / average_voltage) * 0.002016 * 3600 / (96485 * 2 * preset[54])
    auxiliary_per_flow = fsum(loads[name] * size for name, size in sizes_per_flow.items())
    # HTWOL counts rated cooling duty among the electric loads. Use the
    # LBNL 100 kWe CHP gross-to-net design allowance, including its inverter.
    gross_kw = 124
    flow = gross_kw * flow_per_gross_kw
    area = 1000 * gross_kw / (average_voltage * preset[53])
    stack_count = ceil(area / (preset[2] * preset[3]))
    cell_count = stack_count * preset[3]
    sizes = {name: value * flow for name, value in sizes_per_flow.items()}

    rows = []
    def add(stage, label, amount, unit, factor, supplier, decision):
        name, product, location, target_unit = supplier
        rows.append((stage, label, amount, unit, factor, name, product, location, target_unit, decision))

    stack = stack_inventory(add, preset, mass_inputs, densities, area, stack_count, cell_count)

    def size_factor(component, row_number):
        return sizes[component] ** equipment[f"E{row_number}"].value

    bd.projects.set_current(PROJECT, writable=False)
    for component, name, location, row_number, source_value, unit in (
        ("Compressor [kW]", "air compressor production, screw-type compressor, 4kW", "RER", 12, 4, "kW"),
        ("Rectifier [kW]", "inverter production, 0.5kW", "RER", 5, 0.5, "kW"),
        ("Separator [m3]", "expansion vessel production, 80l", "CH", 43, 0.08, "m³"),
        ("Pump [kW]", "pump production, 40W", "RoW", 31, 0.04, "kW"),
        ("Container [m3]", "intermodal shipping container production, 20-foot", "GLO", 62, 33, "m³"),
    ):
        exponent = equipment[f"E{row_number}"].value
        factor = size_factor(component, row_number) / source_value ** exponent
        note = f"SI2 BoP Background exponent {exponent}, scaled from {source_value} {unit} per {name} ({location})."
        if component == "Separator [m3]":
            note += " Use a simple 80 L vessel instead of the 600 L tank with heat exchanger and boiler."
        expand_equipment(add, rows, component, name, location, factor, note)

    for component, row_number, source_row, supplier in (
        ("HEX [m2]", 24, 26, STAINLESS),
        ("HEX [m2]", 24, 27, WORK_CHROMIUM),
        ("Piping [kg]", 55, 57, STAINLESS),
        ("Piping [kg]", 55, 58, WORK_CHROMIUM),
        ("Instrumentation [kW]", 37, 39, market("electronics, for control units")),
        ("Container [m3]", 62, 65, market("concrete, 37MPa", "CH", "cubic meter")),
        ("Chiller [kW]", 49, 51, market("absorption chiller, 100kW", unit="unit")),
    ):
        note = f"SI2 BoP Background row {source_row} using its equipment scaling exponent."
        if component == "HEX [m2]":
            note += " One on-site heat-recovery exchanger represented by plate material and fabrication."
        if component == "Chiller [kW]":
            note += " Preserve the HTWOL cooling proxy, including its direct manufacturing emissions and waste exchanges."
        add("Balance of plant", component, sizes[component], component.split("[")[1].rstrip("]"),
            equipment[f"C{source_row}"].value * size_factor(component, row_number) / sizes[component],
            supplier, note)

    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, exchange_count = inventory_from_ledger(
        ledger_path, database="stem-district-hydrogen-pem", activity=NAME, product=PRODUCT,
        location="CH", code="htwol-2026-district-pem-100-kwe-net", source=SOURCE, scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    checks = (
        ("Net power, kWe", target_kw),
        ("Gross stack power, kWe", gross_kw),
        ("Electrical loss allowance, kW", gross_kw - target_kw),
        ("HTWOL unadjusted auxiliary power at sizing flow, kW", flow * auxiliary_per_flow),
        ("Hydrogen flow for sizing, kg/h", flow),
        ("Average cell voltage, V", average_voltage),
        ("Total active area, m²", area),
        ("Initial stack count", stack_count),
        ("Initial cell count", cell_count),
        ("Active area per cell, m²", area / cell_count),
        ("Initial end-plate count", 2 * stack_count),
        ("Direct catalyst platinum, kg", stack["platinum"]),
        ("Heat exchanger count", 1),
        ("Heat exchanger steel, kg", equipment["C26"].value * size_factor("HEX [m2]", 24)),
        ("Number of bundles per MWe", 10),
        ("Distinct supplier exchanges", exchange_count),
        *sizes.items(),
    )
    documentation = {
        "Quantity checks": checks,
        "README": (
            ("Source and licence", SOURCE),
            ("Model supplement", SOURCE_URL),
            ("Pinned sizing code and density table", CODE_URL),
            ("Licence", "Source spreadsheets CC BY 4.0. Supplier links require licensed ecoinvent."),
            ("Scope", SCOPE),
            ("Net rating", "Use 124 kW gross for 100 kW net from LBNL Table 2-2. That design uses reformate. Apply its electrical loss allowance only. Use HTWOL cell voltage, hydrogen flow and component sizing for the direct-hydrogen plant."),
            ("Gross-to-net design reference", RATING_URL),
            ("Auxiliary load check", "HTWOL assigns a load of 1 kW per kW of rated cooling duty even for its absorption chiller proxy. Its default loss calculation is shown for comparison."),
            ("Stack and materials", "2025 stationary PEM preset. Use original geometry, printed source densities and catalyst loading convention. Record modified 3.12 supplier identities in the ledger."),
            ("Heat recovery", "Use the model's heat-exchanger estimate once for on-site heat recovery. The separator uses a simple vessel and the cooling subsystem retains its separate HTWOL process."),
            ("Equipment", "Apply HTWOL's component-level capacity exponents to reference equipment inventories. Omit mixed disposal flows where recorded; those exclusions can include manufacturing waste."),
            ("Grid and inventory basis", BACKGROUND),
            ("Source ledger SHA-256", hashlib.sha256(ledger_path.read_bytes()).hexdigest()),
            *((path.name + " SHA-256", hashlib.sha256(path.read_bytes()).hexdigest()) for path in sorted(sources.iterdir())),
        ),
    }
    for name, data in documentation.items():
        sheet = workbook.create_sheet(name)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
    for sheet in workbook:
        sheet.column_dimensions["A"].width = 40
        sheet.column_dimensions["B"].width = 52 if sheet.title in ("Inventory", "Source ledger") else 106
    path = DIRECTORY / "district_hydrogen_pem_100_kwe.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    build_workbook()
