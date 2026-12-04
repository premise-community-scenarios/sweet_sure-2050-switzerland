"""Compile the pinned CLIC diesel-hybrid lorries as first-build inventories."""

import argparse
import json
from math import isclose, isfinite

import bw2data as bd

from build_conventional_hybrid import archive_records, first_build_rows
from construction_inventory import scaled_vehicle_rows, scenario_inventory
from map_construction import RUN, WINDOW

LORRY_SPECS = {
    "light": (5563, 3014, "3.5", 16),
    "heavy": (5551, 3002, "26", 28),
}
TRUCK_MODEL = "https://github.com/Laboratory-for-Energy-Systems-Analysis/carculator_truck/blob/44991b63766d65a19e1ae9144b6e89873bc2874a/carculator_truck/inventory.py#L241-L258"
BATTERY_RETIREMENT = "market for used Li-ion battery"
TRACTION_BATTERY = "market for battery, Li-ion, NMC622, rechargeable"
STARTER_BATTERY = "lead acid battery, for lorry"
STARTER_LIFE_YEARS = 5


def main(size="light"):
    version_id, dataset_id, gross_tonnes, treatment_tonnes = LORRY_SPECS[size]
    identifier = f"diesel_hybrid_lorry_{size}"
    database_tag = identifier.replace("_", "-")
    output = RUN / identifier
    vehicle = f"lorry production, diesel hybrid, {gross_tonnes} metric ton"
    catalogue_url = f"https://clic.psi.ch/datasets/lorry-production-diesel-hybrid-{gross_tonnes.replace('.', '')}-metric-ton/"
    maintenance = f"maintenance, lorry {treatment_tonnes} metric ton"
    vehicle_retirement = f"treatment of used lorry, {treatment_tonnes} metric ton"

    receipt, records = archive_records(version_id)
    source = records[version_id]
    if tuple(source[key] for key in ("dataset_id", "name", "semantic_version", "unit", "location")) != (
        dataset_id, vehicle, "1.0.1", "unit", "RER"
    ):
        raise ValueError("Unexpected CLIC diesel-hybrid lorry reference")
    inventory = source["inventory_snapshot"]
    exchanges = inventory["exchanges"]
    production, = [ex for ex in exchanges if ex["type"] == "production"]
    if (production["name"], production["amount"], production["unit"]) != (vehicle, 1, "unit"):
        raise ValueError("Expected one lorry per reference exchange")
    purchases = {ex["name"]: ex["amount"] for ex in exchanges if ex["type"] == "technosphere"}
    used = {name for name, amount in purchases.items() if amount < 0}
    if (
        used != {vehicle_retirement, BATTERY_RETIREMENT}
        or not isclose(purchases[maintenance], -purchases[vehicle_retirement])
        or not isclose(purchases[TRACTION_BATTERY], -purchases[BATTERY_RETIREMENT])
    ):
        raise ValueError("Unexpected maintenance or retirement exchanges in the CLIC lorry")
    provenance = json.loads(inventory["vehicle inventory provenance"])
    parameters = provenance["baseline vehicle parameters"]
    traction_replacements = parameters["battery lifetime replacements"]
    if not isfinite(traction_replacements) or traction_replacements < 0:
        raise ValueError("Invalid traction-battery replacement count in the CLIC lorry")
    traction_packs = 1 + traction_replacements
    traction_kg = purchases[TRACTION_BATTERY] / traction_packs
    starter_packs = max(1, parameters["lifetime kilometers"] / parameters["kilometers per year"] / STARTER_LIFE_YEARS)
    starter_kg = purchases[STARTER_BATTERY] / starter_packs
    scope = (
        f"One first build of the CLIC {gross_tonnes} tonne diesel-hybrid lorry v1.0.1. Remove maintenance and "
        "lorry and traction battery retirement. Keep the archived manufacturing inputs, including "
        f"{traction_kg:.3f} kg of the NMC622 traction-battery manufacturing proxy. "
        f"The archived high-power LFP performance model uses {parameters['energy battery mass']:.3f} kg. "
        f"Divide the lifetime lead-acid battery purchase by {starter_packs:.6f} to recover one "
        f"{starter_kg:.3f} kg initial starter battery. Scenario suppliers use ecoinvent 3.12 cutoff."
    )
    if traction_replacements:
        scope += (
            f"Divide the archived traction battery purchase by {traction_packs:.8f} "
            "to recover the first-fit manufacturing mass."
        )

    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [r for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]]
    anchor, = [r["database"] for r in databases if r["scenario"] == "SPS1_bas0" and r["year"] == WINDOW[0]]
    exclusions = {maintenance: "Remove maintenance from first-build demand."}
    scaling = {STARTER_BATTERY: (
        1 / starter_packs, "Keep one lead-acid starter battery using the model's five-year replacement period.",
    )}
    if traction_replacements:
        scaling[TRACTION_BATTERY] = (
            1 / traction_packs, "Divide the archived manufacturing mass by one plus fractional traction-battery replacements.",
        )
    scenario_rows = {
        r["database"]: list(scaled_vehicle_rows(
            first_build_rows(r["database"], inventory, {}, excluded_purchases=exclusions), scaling,
        ))
        for r in databases
    }
    workbook = scenario_inventory(
        output, scenario_rows, anchor, database=f"stem-{database_tag}",
        activity=f"{vehicle}, initial build", product=f"{gross_tonnes} metric ton diesel-hybrid lorry, initial build",
        location="RER", code=f"clic-{version_id}-{database_tag}-first-build",
        source=catalogue_url, scope=scope,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", scope),
        ("CLIC dataset", catalogue_url),
        ("CLIC archive version record", version_id),
        ("Published version", source["semantic_version"]),
        ("CLIC archive", f"https://zenodo.org/records/{receipt['record_id']}"),
        ("Archive SHA-256", receipt["sha256"]),
        ("Starter battery replacement model", TRUCK_MODEL),
        ("Model distance over the vehicle lifetime, km", parameters["lifetime kilometers"]),
        ("Model annual distance, km/year", parameters["kilometers per year"]),
        ("Starter battery service life, years", STARTER_LIFE_YEARS),
        ("Lifetime starter battery purchase, kg", purchases[STARTER_BATTERY]),
        ("First-fit starter battery purchase, kg", starter_kg),
        ("First-fit traction battery manufacturing proxy, kg", traction_kg),
        ("Traction battery physical performance-model mass, kg", parameters["energy battery mass"]),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    if traction_replacements:
        docs.append(("Lifetime traction battery proxy purchase, kg", purchases[TRACTION_BATTERY]))
        docs.append(("Fractional traction battery replacements", traction_replacements))
    docs.column_dimensions["A"].width = 52
    docs.column_dimensions["B"].width = 115
    path = output / f"{identifier}.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", choices=LORRY_SPECS, default="light")
    main(parser.parse_args().size)
