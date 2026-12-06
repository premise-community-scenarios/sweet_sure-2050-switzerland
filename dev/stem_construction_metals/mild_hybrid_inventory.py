"""Reuse the conventional car first-build inventory with its alternator removed."""

import json
from math import pi, sqrt

import bw2data as bd

from build_conventional_hybrid import ENGINE, ENGINE_VERSION, archive_records, engine_purchase_limits, first_build_rows
from map_construction import RUN, WINDOW

NOTTER = "https://ndownloader.figshare.com/files/4414579#page=5"
ENGINE_REFERENCE_KG = 203.2019
ALTERNATOR_INSTALLED_KG = 6
# Notter Table S2 lists 4 kg steel, 1 kg aluminium and 1 kg copper installed.
# CLIC uses the same fabrication factors per 203.2019 kg dry equipment.
ALTERNATOR_DEDUCTIONS = {
    "market for steel, low-alloyed": 5.0,
    "market for aluminium, cast alloy": 1.25,
    "market for copper, cathode": 1.0,
    "metal working, average for steel product manufacturing": 5.0,
    "metal working, average for aluminium product manufacturing": 1.25,
    "metal working, average for copper product manufacturing": 1.0,
    "iron scrap, unsorted, Recycled Content cut-off": -1.0,
    "aluminium scrap, new, Recycled Content cut-off": -0.25,
}
ALTERNATOR_DEDUCTIONS_PER_KG = {
    name: amount / ENGINE_REFERENCE_KG for name, amount in ALTERNATOR_DEDUCTIONS.items()
}


def base_vehicle_rows(base_car):
    receipt, records = archive_records(ENGINE_VERSION)
    engine = records[ENGINE_VERSION]
    if (engine["name"], engine["semantic_version"]) != (ENGINE, "1.0.0"):
        raise ValueError("Unexpected archived combustion equipment reference")
    engine_limits = engine_purchase_limits(engine["inventory_snapshot"]["exchanges"])
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [r for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]]
    anchor, = [r["database"] for r in databases if r["scenario"] == "SPS1_bas0" and r["year"] == WINDOW[0]]
    scenario_rows = {}
    for record in databases:
        database = record["database"]
        car = bd.get_node(database=database, name=base_car, location="RER", unit="unit")
        reference, = car.production()
        if reference.input.key != car.key or reference["amount"] != 1 or any(car.biosphere()):
            raise ValueError(f"Unexpected base vehicle boundary for {car.key}")
        exchanges = []
        for exc in car.technosphere():
            provider = exc.input
            if provider.key[0] != database:
                raise ValueError(f"Vehicle supplier outside {database}: {provider.key}")
            exchanges.append({"amount": exc["amount"], "type": "technosphere", **{
                field: provider[field] for field in ("name", "reference product", "location", "unit")
            }})
        scenario_rows[database] = first_build_rows(
            database, {"exchanges": exchanges}, engine_limits, engine_deductions=ALTERNATOR_DEDUCTIONS_PER_KG,
        )
    return scenario_rows, anchor, receipt["sha256"]


def equipment_rows(database, inputs):
    for label, name, product, location, amount, evidence in inputs:
        provider = bd.get_node(database=database, name=name, product=product, location=location, unit="kilogram")
        yield ("Mild-hybrid equipment", label, amount, "kilogram", 1, provider["name"],
               provider["reference product"], provider["location"], provider["unit"], evidence)


def claw_pole_rows(rows, rotary_mass_kg, evidence):
    # Reuse the replaced alternator's metal, fabrication and scrap recipe
    # at the mass of the new machine and with the same scenario suppliers.
    motor_scale = ENGINE_REFERENCE_KG * rotary_mass_kg / ALTERNATOR_INSTALLED_KG
    for stage, label, amount, unit, _, supplier, product, location, target_unit, _ in rows:
        if stage == "Replaced alternator":
            yield ("Belt starter-generator machine", label, -amount, unit, motor_scale,
                   supplier, product, location, target_unit, evidence)


def cable_masses(length_m, copper_area_mm2, jacket_mm):
    copper_kg = length_m * copper_area_mm2 * 1e-6 * 8_960
    radius_mm = sqrt(copper_area_mm2 / pi)
    jacket_area_mm2 = pi * ((radius_mm + jacket_mm)**2 - radius_mm**2)
    pvc_kg = length_m * jacket_area_mm2 * 1e-6 * 1_400
    return copper_kg, pvc_kg
