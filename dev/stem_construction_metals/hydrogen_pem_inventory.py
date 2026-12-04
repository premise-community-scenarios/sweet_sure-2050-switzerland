"""HTWOL stack inputs and equipment manufacturing recipes for hydrogen CHP."""

import ast
import csv
from math import fsum

import bw2data as bd

PROJECT = "sweet-sure-sps-construction-metals"
BACKGROUND = "stem-SPS1_bas0-2025-ecoinvent-3.12-cutoff"

EUROPE = "Europe without Switzerland"
STAINLESS = ("market for steel, chromium steel 18/8, hot rolled", "steel, chromium steel 18/8, hot rolled", "GLO", "kilogram")
WORK_CHROMIUM = ("market for metal working, average for chromium steel product manufacturing", "metal working, average for chromium steel product manufacturing", "GLO", "kilogram")
MEDIUM_VOLTAGE = ("market group for electricity, medium voltage", "electricity, medium voltage", EUROPE, "kilowatt hour")
PROCESS_HEAT = ("market for heat, district or industrial, natural gas", "heat, district or industrial, natural gas", EUROPE, "megajoule")


def market(product, location="GLO", unit="kilogram"):
    return f"market for {product}", product, location, unit


def matrix_row(path, label):
    with path.open(newline="", encoding="utf-8") as stream:
        columns, *rows = csv.reader(stream, delimiter=";")
    values, = (row for row in rows if row[0] == label)
    return {name: float(value) for name, value in zip(columns[1:], values[1:], strict=True)}


def stack_inventory(add, preset, mass_inputs, densities, area, stack_count, cell_count, *, graphite_plates=False):
    def stack_input(label, mass, multiplier, supplier, source_row, decision=""):
        add("Stack", label, mass, "kg component", multiplier, supplier, f"SI2 Material Background row {source_row}. {decision}")

    paper = fsum(area * preset[start] * 1e-6 * preset[start + 1] * densities["Carbon Paper"] for start in (7, 11))
    catalyst = fsum(area * preset[start - 2] * ast.literal_eval(preset[start])[1] * 0.01 for start in (10, 14))
    membrane = area * preset[23] * 1e-6 * preset[24] * densities["Nafion"]
    plate = area * preset[27] * 1e-6 * preset[28] * densities["Stainless Steel"]
    graphite = area * preset[28] * ast.literal_eval(preset[30])[1] * 0.01
    frame = area * preset[31]
    copper = area * preset[33]
    sealant = area * preset[35]
    endplate = 2 * stack_count * (area / cell_count) * preset[37] * 1e-6 * preset[38] * densities["Aluminium"]

    stack_input("Carbon paper, polymer precursor", paper, mass_inputs["C128"].value * mass_inputs["C120"].value, market("styrene-acrylonitrile copolymer"), "120, 128", "Use regionalised GLO market. Retain HTWOL's precursor proxy.")
    stack_input("Carbon paper, PTFE", paper, mass_inputs["C129"].value, market("polytetrafluoroethylene"), 129)
    stack_input("Carbon paper, graphite feed", paper, mass_inputs["C130"].value, market("synthetic graphite, battery grade", "RoW"), 130)
    stack_input("Carbon paper, process scrap", paper, -mass_inputs["C131"].value, ("market group for waste plastic, mixture", "waste plastic, mixture", EUROPE, "kilogram"), 131, "Waste from manufacturing.")
    stack_input("Carbon paper, manufacturing electricity", paper, mass_inputs["C128"].value * mass_inputs["C121"].value + mass_inputs["C132"].value, MEDIUM_VOLTAGE, "121, 128, 132")
    stack_input("Carbon paper, steam", paper, mass_inputs["C128"].value * mass_inputs["C122"].value, market("heat, from steam, in chemical industry", "RER", "megajoule"), "122, 128")
    stack_input("Carbon paper, gas process heat", paper, mass_inputs["C133"].value, PROCESS_HEAT, 133)
    stack_input("Carbon paper, other process heat", paper, mass_inputs["C134"].value, market("heat, district or industrial, other than natural gas", EUROPE, "megajoule"), 134)
    stack_input("Catalyst support carbon", catalyst, mass_inputs["C140"].value, market("carbon black"), 140)
    stack_input("Catalyst platinum", catalyst, mass_inputs["C141"].value, market("platinum"), 141, "Use the GLO market available in all scenario years. Follow the calculator's Pt/C loading convention.")
    stack_input("Membrane, tetrafluoroethylene", membrane, mass_inputs["C147"].value + mass_inputs["C149"].value, market("tetrafluoroethylene"), "147, 149")
    for source_row, supplier in (
        (148, market("sulfur trioxide", "RER")),
        (150, market("sodium hypochlorite, without water, in 15% solution state", "RER")),
        (151, market("sodium hydroxide, without water, in 50% solution state", "RER")),
        (152, market("soda ash, dense")),
        (153, market("chemical factory, organics", unit="unit")),
        (154, PROCESS_HEAT),
        (155, ("market for transport, freight, lorry, unspecified", "transport, freight, lorry, diesel, unspecified", "RER", "ton kilometer")),
        (156, ("transport, freight train, electric", "transport, freight train", EUROPE, "ton kilometer")),
    ):
        stack_input("Membrane, manufacturing inputs", membrane, mass_inputs[f"C{source_row}"].value, supplier, source_row)
    for source_row, supplier in (
        (157, market("spent solvent mixture", EUROPE)),
        (158, market("waste plastic, mixture", "CH")),
        (159, market("bilge oil", "CH")),
    ):
        stack_input("Membrane, manufacturing waste", membrane, -mass_inputs[f"C{source_row}"].value, supplier, source_row)
    if not graphite_plates:
        stack_input("Carbon coating", graphite, mass_inputs["C188"].value, market("synthetic graphite, battery grade", "RoW"), 188)
    steel_parts = [("Frame and screws", frame)]
    if graphite_plates:
        plate = area * preset[27] * 1e-6 * preset[28] * 1850
        note = "Nedstack graphite-composite proxy. HTWOL plate geometry, 1,850 kg/m³ and 80:20 graphite to resin by mass."
        stack_input("Bipolar plate composite, graphite", plate, .8, market("synthetic graphite, battery grade", "RoW"), "preset 28–30", note)
        stack_input("Bipolar plate composite, binder", plate, .2, market("phenolic resin", "RER"), "preset 28–30", note)
    else:
        steel_parts.insert(0, ("Bipolar plates", plate))
    for label, mass in steel_parts:
        stack_input(label, mass, 1, STAINLESS, "220–238", "Source preset specifies stainless steel. Use chromium steel for that material instead of SI2's low-alloy steel proxy.")
        stack_input(label, mass, 1, WORK_CHROMIUM, "220–238")
    stack_input("Current collectors", copper, 1, market("copper, cathode"), 273)
    stack_input("Current collector rolling", copper, 1, ("sheet rolling, copper", "sheet rolling, copper", "RER", "kilogram"), 274)
    stack_input("Sealant", sealant, 1, market("glass wool mat"), 280)
    for source_row, grade in ((258, "cast alloy"), (259, "wrought alloy")):
        stack_input("Aluminium end plates", endplate, mass_inputs[f"C{source_row}"].value, market(f"aluminium, {grade}"), source_row)
    stack_input("End plate fabrication", endplate, 1, market("metal working, average for aluminium product manufacturing"), 260)

    return {
        "platinum": catalyst * mass_inputs["C141"].value,
        "plate": plate,
        "total": fsum((paper, catalyst, membrane, plate, frame, copper, sealant, endplate, 0 if graphite_plates else graphite)),
    }


def expand_equipment(add, rows, component, name, location, factor, note):
    node = bd.get_node(database=BACKGROUND, name=name, location=location, unit="unit")
    if any(node.biosphere()):
        raise ValueError(f"Production proxy has direct biosphere exchanges: {node.key}")
    for exchange in node.technosphere():
        provider = exchange.input
        if exchange["amount"] < 0:
            rows.append(("Excluded disposal", f"{name}: {provider['name']} ({provider['location']})",
                         exchange["amount"] * factor, provider["unit"], "", "", "", "", "",
                         "Negative inputs in manufacturing-and-disposal proxy. Some may represent factory waste; separation was unavailable."))
            continue
        if exchange["amount"] > 0:
            selector = tuple(provider[field] for field in ("name", "reference product", "location", "unit"))
            provider_note = note
            if selector == market("aluminium, cast alloy", "World"):
                selector = market("aluminium, cast alloy")
                provider_note += " Use the GLO market available in all scenario years."
            add("Balance of plant", component, exchange["amount"], provider["unit"], factor, selector, provider_note)
