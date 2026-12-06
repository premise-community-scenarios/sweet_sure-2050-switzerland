"""Resolve an annualized road-service budget from the source vehicle inventories."""

import json
from math import isclose
import re

import bw2data as bd

from build_conventional_hybrid import archive_sources
from build_maintenance_register import read
from map_construction import RUN, WINDOW, dataset_index, resolve_activity, write_csv


ROOT = RUN / "maintenance"
EXACT_SERVICE = "maintenance, passenger car"
ELECTRIC_SERVICE = (
    "maintenance, passenger car, electric, without battery", "GLO",
    "maintenance, passenger car, electric, without battery",
)
VAN_SERVICE = "maintenance, light commercial vehicle", "RER", "maintenance, light commercial vehicle"
DRY_TANK = "fuel tank, compressed hydrogen gas, 700bar, with HDPE liner"
MASS = re.compile(r"Curb mass \(excl\. driver and cargo\):\s*([\d.]+)", re.IGNORECASE)
MILEAGE = re.compile(r"Km over lifetime:\s*([\d.]+)", re.IGNORECASE)
BATTERY = re.compile(r"Mass of battery:\s*([\d.]+)\s*\[?kg", re.IGNORECASE)
HYBRID = re.compile(r"(diesel|gasoline)_(mild_)?hybrid_(mini|small|medium|large)")


def vehicle_metadata(node):
    comment = node["comment"]
    kilometers = [float(value) for value in MILEAGE.findall(comment)]
    if not kilometers or max(kilometers) - min(kilometers) > 1 or not (mass := MASS.search(comment)):
        raise ValueError(f"Missing or inconsistent lifetime mileage and mass in {node['name']}")
    return kilometers[0], float(mass[1])


def service_source(transport, construction_code):
    for node in transport:
        if node["unit"] != "kilometer":
            raise ValueError(f"Unrecognized road service unit in {node.key}")
        purchases = list(node.technosphere())
        if not (maintenance := [e for e in purchases if e.input["name"] == EXACT_SERVICE]):
            continue
        service, = maintenance
        vehicle, = [e for e in purchases if e.input.key == (node.key[0], construction_code)]
        return node, service, vehicle["amount"]
    raise ValueError(f"No linked vehicle and service for {construction_code}")


def service_row(asset, database, node, amount, source, miles, mass, basis):
    if node.key[0] != database or node["unit"] != "unit" or not amount > 0:
        raise ValueError(f"Unexpected maintenance provider in {database}/{asset}")
    return {"equipment": asset, "database": database, "name": node["name"],
            "product": node["reference product"], "location": node["location"], "unit": node["unit"],
            "code": node.key[1], "lifetime_amount": amount, "km_lifetime": miles, "curb_mass_kg": mass,
            "source": source, "basis": basis}


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    editions = [e["database"] for e in catalogue["databases"] if WINDOW[0] <= e["year"] <= WINDOW[1]]
    cars = {r["equipment"] for r in read(ROOT / "asset_review.csv") if r["groups"] == "cars"}
    components = {r["equipment"]: r for r in read(RUN / "construction_mapping/construction_components.csv")
                  if r["equipment"] in cars}
    source_names = {asset: "transport, " + asset.removesuffix("d") if asset.endswith("EURO-6d")
                    else f"transport, {asset}" for asset in components}
    hybrids = {}
    for asset in cars - components.keys():
        key = HYBRID.fullmatch(asset)
        if key is None:
            raise ValueError(f"Unrecognized custom road asset {asset}")
        fuel, mild, size = key.groups()
        if (fuel, size) not in hybrids:
            _, row, _ = archive_sources(fuel, size)
            hybrids[fuel, size] = row
    results = []
    tanks = []
    for database in editions:
        index = dataset_index(database, {*components, *source_names.values(), EXACT_SERVICE, ELECTRIC_SERVICE[0], VAN_SERVICE[0]})
        standard = bd.get_node(database=database, code=resolve_activity(index, (EXACT_SERVICE, "RER", "passenger car maintenance"))[2])
        electric = bd.get_node(database=database, code=resolve_activity(index, ELECTRIC_SERVICE)[2])
        van = bd.get_node(database=database, code=resolve_activity(index, VAN_SERVICE)[2])
        for asset, row in sorted(components.items()):
            build = resolve_activity(index, (row["dataset"], row["location"], row["reference_product"]))
            construction = bd.get_node(database=database, code=build[2])
            nodes = []
            for location in ("NEU", "EUR", "RER"):
                name = source_names[asset]
                product = "transport, passenger car, EURO-6" if name.endswith("EURO-6") else "transport, passenger car"
                match = resolve_activity(index, (name, location, product))
                if match:
                    nodes.append(bd.get_node(database=database, code=match[2]))
            transport, source, construction_coefficient = service_source(nodes, construction.key[1])
            miles, mass = vehicle_metadata(construction)
            if not isclose(miles * construction_coefficient, 1, rel_tol=1e-5):
                raise ValueError(f"Vehicle lifetime mismatch in {transport.key}")
            identity = f"{transport['name']} ({transport['location']}, {transport.key[1]})"
            if asset.startswith(("passenger car, battery electric", "passenger car, fuel cell electric")):
                pack = BATTERY.search(construction["comment"])
                battery_mass = float(pack[1]) if pack else 0
                if asset.startswith("passenger car, battery electric") and not 0 < battery_mass < mass:
                    raise ValueError(f"Missing battery mass in {construction.key}")
                results.append(service_row(asset, database, electric, miles / 150000 * (mass - battery_mass) / 1267,
                                           identity, miles, mass, "Swiss electric passenger-car service analogue. "
                                           "Scale the 150,000 km and 1,267 kg battery-excluded reference. "
                                           "Exclude traction equipment. FCEV balance of plant and stack service are open."))
                if asset.startswith("passenger car, fuel cell electric"):
                    tank, = [e for e in construction.technosphere() if e.input["name"] == DRY_TANK]
                    node = tank.input
                    if (node["reference product"], node["location"], node["unit"]) != ("Hydrogen tank", "RER", "kilogram"):
                        raise ValueError(f"Unexpected dry hydrogen vessel reference {node.key}")
                    if any(e["amount"] < 0 for e in node.technosphere()):
                        raise ValueError(f"Check the vessel production boundary in {node.key}")
                    tanks.append({"equipment": asset, "database": database, "name": node["name"],
                                  "product": node["reference product"], "location": node["location"],
                                  "unit": node["unit"], "code": node.key[1], "amount": tank["amount"]})
            else:
                results.append(service_row(asset, database, source.input, source["amount"] / construction_coefficient,
                                           identity, miles, mass, "Exact linked CLIC/carculator lifetime service dose."))
        for asset in sorted(cars - components.keys()):
            fuel, mild, size = HYBRID.fullmatch(asset).groups()
            row = hybrids[fuel, size]
            miles, mass = vehicle_metadata(row["inventory_snapshot"])
            status = "Same-size conventional hybrid service analogue for the custom mild hybrid." if mild else "Carculator mass and lifetime rule for the custom conventional hybrid."
            results.append(service_row(asset, database, standard, miles / 150000 * mass / 1240,
                                       f"Archived CLIC version {row['id']} ({row['name']})", miles, mass, status))
        results.append(service_row("light commercial vehicle production", database, van, 1,
                                   "ecoinvent light commercial vehicle lifetime service package", "", "",
                                   "One service package per mapped generic van, consistent with the linked "
                                   "ecoinvent transport ratio. Gasoline-specific service differences are open."))
    expected = {(asset, database) for asset in cars | {"light commercial vehicle production"} for database in editions}
    if len(results) != len(expected) or {(r["equipment"], r["database"]) for r in results} != expected:
        raise ValueError("Road maintenance has missing or duplicate design-edition rows")
    write_csv(ROOT / "road_service_inventories.csv", results)
    write_csv(ROOT / "road_tank_inventories.csv", tanks)


if __name__ == "__main__":
    main()
