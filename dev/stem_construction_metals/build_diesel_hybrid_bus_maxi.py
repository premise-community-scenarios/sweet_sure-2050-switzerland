"""Compile pinned CLIC diesel-hybrid buses and coaches for first-build demand."""

import argparse
import json
from math import fsum, isclose

import bw2data as bd

from build_conventional_hybrid import archive_records, first_build_rows
from construction_inventory import scaled_vehicle_rows, scenario_inventory
from map_construction import RUN, WINDOW

BUS_SPECS = {
    "maxi": ("diesel_hybrid_bus_maxi", 4715, 1662, "13m single deck urban bus", "13 m single-deck diesel-hybrid urban bus"),
    "midi": ("diesel_hybrid_bus_midi", 4717, 1664, "9m midibus", "9 m diesel-hybrid midibus"),
    "mega": ("diesel_hybrid_bus_mega", 4716, 1663, "18m articulated urban bus", "18 m articulated diesel-hybrid urban bus"),
    "coach-maxi": (
        "diesel_hybrid_coach_maxi", 4714, 1661, "13m single deck coach bus", "13 m single-deck diesel-hybrid coach",
    ),
    "coach-midi": (
        "diesel_hybrid_coach_midi", 4714, 1661, "13m single deck coach bus", "9.48 m single-deck diesel-hybrid coach proxy",
    ),
    "coach-mini": (
        "diesel_hybrid_coach_mini", 4714, 1661, "13m single deck coach bus", "8.475 m single-deck diesel-hybrid coach proxy",
    ),
    "coach-mega": (
        "diesel_hybrid_coach_mega", 4712, 1659, "13m double deck coach bus", "13 m double-deck diesel-hybrid coach",
    ),
}
COACH_BODY_REFERENCES = {
    "coach-midi": (13, 9.48, "TEMSA MD9", "https://www.temsa.com/en/Images/pdf/Temsa_MD9coach_EN_150925.pdf#page=8"),
    "coach-mini": (13, 8.475, "Otokar Navigo T 8", "https://www.otokareurope.com/en/vehicles/navigo-t-8/"),
}
MAINTENANCE = "maintenance, bus"
RETIREMENT = "treatment of used bus"
BATTERY_MIX = "battery capacity supply, Li-ion MIX, static, ecoinvent 3.12"
BATTERY_RETIREMENT = "market for used Li-ion battery"
TRACTION_MOTOR = "traction powertrain production, permanent magnet motor"
FRAME = "frame, blanks and saddle, for lorry"
LIGHTWEIGHTING = "glider lightweighting"
ASSEMBLY = "assembly operation, for lorry"
SCOPE = (
    "Remove maintenance, bus retirement and battery retirement. Resolve the retained purchases "
    "against each ecoinvent 3.12 cutoff scenario database. The original vehicle is a "
    "modelled generic bus whose PDU includes an unresolved 0.850438 kg material balance."
)


def bus_rows(database, inventory):
    battery = bd.get_node(database=database, name=BATTERY_MIX, product="electricity storage capacity",
                          location="GLO", unit="kilowatt hour")
    amounts = [(ex.input["name"], ex["amount"], ex.input["unit"]) for ex in battery.technosphere()]
    (retirement_name, retirement_mass, retirement_unit), = [
        (name, -amount, unit) for name, amount, unit in amounts if amount < 0
    ]
    if (retirement_name, retirement_unit) != (BATTERY_RETIREMENT, "kilogram") or not isclose(
        retirement_mass, fsum(amount for _, amount, unit in amounts if amount > 0 and unit == "kilogram")
    ):
        raise ValueError(f"Unexpected battery manufacturing and retirement quantities in {battery.key}")
    return first_build_rows(
        database, inventory, {},
        excluded_purchases={MAINTENANCE: "Remove the maintenance exchange from first-build demand."},
        component_retirement={BATTERY_MIX: BATTERY_RETIREMENT},
    )


def coach_body_scaling(exchanges, source_length_m, target_length_m):
    amounts = {ex["name"]: ex["amount"] for ex in exchanges
               if ex["type"] == "technosphere" and ex["unit"] == "kilogram"}
    length_ratio = target_length_m / source_length_m
    # The lightweighting exchange represents material substitution and mass
    # saved. Subtract the net frame mass reduction from the archived curb mass.
    frame_mass_kg = amounts[FRAME] - amounts[LIGHTWEIGHTING]
    assembly_kg = amounts[ASSEMBLY]
    scaled_assembly_kg = assembly_kg - frame_mass_kg * (1 - length_ratio)
    return {
        FRAME: (length_ratio, "Scale the body and chassis frame by the reference length ratio."),
        LIGHTWEIGHTING: (length_ratio, "Scale the frame mass savings by the same length ratio."),
        ASSEMBLY: (
            scaled_assembly_kg / assembly_kg,
            "Subtract the net frame mass reduction from the archived curb mass used for assembly.",
        ),
    }, scaled_assembly_kg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", choices=BUS_SPECS, default="maxi", help="STEM bus or coach size")
    size = parser.parse_args().size
    identifier, version_id, dataset_id, bus_name, description = BUS_SPECS[size]
    vehicle = f"passenger bus, diesel hybrid, {bus_name}, EURO-VI"
    slug = vehicle.lower().replace(",", "").replace(" ", "-")
    url = f"https://clic.psi.ch/datasets/{slug}/"
    output = RUN / identifier
    database_name = identifier.replace("_", "-")
    receipt, records = archive_records(version_id)
    source = records[version_id]
    if tuple(source[field] for field in ("dataset_id", "name", "semantic_version", "unit", "location")) != (
        dataset_id, vehicle, "1.0.1", "unit", "RER"
    ):
        raise ValueError(f"Unexpected CLIC diesel-hybrid bus reference for {size}")
    inventory = source["inventory_snapshot"]
    exchanges = inventory["exchanges"]
    production, = [ex for ex in exchanges if ex["type"] == "production"]
    if (production["name"], production["amount"], production["unit"]) != (vehicle, 1, "unit"):
        raise ValueError("Expected one bus per reference exchange")
    lifecycle = [
        (ex["name"], ex["amount"], ex["unit"]) for ex in exchanges
        if ex["type"] == "technosphere" and (ex["name"] == MAINTENANCE or ex["amount"] < 0)
    ]
    (maintenance_name, maintenance_amount, maintenance_unit), (retirement_name, _, retirement_unit) = sorted(lifecycle)
    if (
        (maintenance_name, maintenance_unit) != (MAINTENANCE, "unit")
        or (retirement_name, retirement_unit) != (RETIREMENT, "unit")
        or maintenance_amount <= 0
    ):
        raise ValueError("Unexpected maintenance or retirement exchanges in the CLIC bus")
    battery_kwh, = [ex["amount"] for ex in exchanges if ex["name"] == BATTERY_MIX]
    traction_mass_kg, = [ex["amount"] for ex in exchanges if ex["name"] == TRACTION_MOTOR]
    scope = (
        f'One first build of the CLIC {description}, v{source["semantic_version"]}. '
        f"Keep the archived manufacturing exchanges, including one {battery_kwh:g} kWh first-fit battery, "
        f"{traction_mass_kg:.3f} kg electric powertrain, inverter and one high-voltage distribution unit. {SCOPE}"
    )
    activity = f"{vehicle.lower()}, initial build"
    body_reference = COACH_BODY_REFERENCES.get(size)
    if body_reference:
        source_length_m, target_length_m, model, dimensions_url = body_reference
        scaling, assembly_kg = coach_body_scaling(exchanges, source_length_m, target_length_m)
        activity = f"{description}, initial build"
        scope = (
            f"One first build using the CLIC {source_length_m:g} m single-deck diesel-hybrid coach v1.0.1 "
            f"with body and chassis scaled to the {target_length_m:g} m {model}. Scale the frame and glider "
            f"lightweighting by {target_length_m / source_length_m:.6f}. Use {assembly_kg:.2f} kg of assembly "
            f"after subtracting the net frame mass reduction. Keep the {battery_kwh:g} kWh battery, "
            f"{traction_mass_kg:.3f} kg electric powertrain and other equipment as source proxies. {SCOPE}"
        )

    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [record for record in catalogue["databases"] if WINDOW[0] <= record["year"] <= WINDOW[1]]
    anchor, = [r["database"] for r in databases if r["scenario"] == "SPS1_bas0" and r["year"] == WINDOW[0]]
    scenario_rows = {r["database"]: bus_rows(r["database"], inventory) for r in databases}
    if body_reference:
        scenario_rows = {
            database: list(scaled_vehicle_rows(rows, scaling)) for database, rows in scenario_rows.items()
        }
    workbook = scenario_inventory(
        output, scenario_rows, anchor, database=f"stem-{database_name}",
        activity=activity,
        product=f"{description}, initial build", location="RER",
        code=f"clic-{version_id}-{database_name}-first-build", source=url, scope=scope,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", scope),
        ("CLIC dataset", url),
        ("Published dataset version", source["semantic_version"]),
        ("CLIC archive version record", version_id),
        ("CLIC archive", f"https://zenodo.org/records/{receipt['record_id']}"),
        ("Archive SHA-256", receipt["sha256"]),
        ("Vehicle count per STEM addition", 1),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    if body_reference:
        docs.append(("Coach dimensions reference", dimensions_url))
        docs.append(("Source and proxy lengths, m", f"{source_length_m:g} and {target_length_m:g}"))
        docs.append(("Body and chassis scaling factor", target_length_m / source_length_m))
        docs.append(("Recalculated assembly amount, kg", assembly_kg))
    docs.column_dimensions["A"].width = 40
    docs.column_dimensions["B"].width = 115
    path = output / f"{identifier}.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
