"""Trace explicit metal purchases in the first equipment tiers of construction."""

import argparse
from functools import lru_cache
import json
from pathlib import Path
import re

import bw2data as bd
import pandas as pd

from .material_intensity_audit import OUTPUT, REGISTRY, ratings
from .score_lifecycle import EVENT, RUN, load_demands
from .vehicle_pack_hardware import PackHardware


CONTINUE = re.compile(
    r"\b(glider|lightweighting|chassis|vehicle body|powertrain|gearbox|traction motor|engine|alternator|"
    r"battery|converter|inverter|turbine|generator|transformer|"
    r"heat pump|boiler|furnace|compressor|electrolyzer|electrolyser|"
    r"fuel cell|photovoltaic|solar cell|solar wafer|solar collector|cable|electric wire|"
    r"drilled well|geothermal well|well, drilled|switchgear|printed wiring board|"
    r"electronics, for control units|capacitor|anode|cathode)\b", re.I
)


def metal_products():
    source = json.loads(REGISTRY.read_text())["methods"]
    wanted = {"Iron and steel alloys", "Aluminium alloys", "Tantalum", "Copper", "Platinum", "Iridium",
              "Neodymium", "Praseodymium", "Dysprosium", "Holmium", "Terbium", "Zirconium", "Yttrium",
              "Silver", "Palladium", "Rhodium"}
    products = {}
    for method in source:
        if method["label"] not in wanted or method["family"] not in {"Refined-metal inputs", "Alloy inputs"}:
            continue
        for record in method["definition"]["products"]:
            if method["label"] == "Iron and steel alloys" and record["product"] == "pig iron":
                continue
            products[record["product"]] = (method["label"], record["factor"])
    products.update({p: ("Iron and steel alloys", 1) for p in (
        "reinforcing steel", "electrical steel, non-oriented", "electrical steel, grain-oriented"
    )})
    products.update({p: ("Copper", 1) for p in ("copper, cathode", "copper, anode")})
    products.update({p: ("Aluminium alloys", 1) for p in ("aluminium, primary, ingot", "aluminium, primary, liquid")})
    products.update({"nickel, class 1": ("Nickel", 1), "cobalt": ("Cobalt", 1)})
    return products


@lru_cache(maxsize=None)
def child_links(activity):
    return [(exchange.input, float(exchange["amount"])) for exchange in activity.technosphere()
            if exchange["amount"]]


def trace(node, demand, terminals, path=(), depth=0, limit=5):
    if node.key in {activity.key for activity in path}:
        return
    product = node["reference product"]
    path = (*path, node)
    if node["name"].startswith("treatment of") or product.startswith(("used ", "scrap ")):
        return
    if node["unit"] == "kilogram" and product in terminals:
        label, factor = terminals[product]
        yield label, product, node["location"], demand * factor, depth, " > ".join(n["name"] for n in path)
        return
    if depth >= limit or (depth and not CONTINUE.search(product)):
        return
    market = node["name"].startswith(("market for ", "market group for "))
    for provider, amount in child_links(node):
        if market and provider["reference product"] != product:
            continue
        yield from trace(provider, amount * demand, terminals, path, depth + 1, limit)


def build(output):
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    cohorts = pd.read_csv(RUN / "end_of_life/retirement_cohorts.csv")
    editions = cohorts.sort_values(["installation_year", "scenario"]).drop_duplicates("equipment")
    keys = ["scenario", "stem_variable", "installation_year"]
    hardware = PackHardware()
    first_builds = []
    for scenario, selected in editions.groupby("scenario"):
        rows = load_demands(scenario)
        rows = rows.loc[rows.included & rows.phase.eq("construction") & rows.is_linked & ~rows.is_biosphere]
        rows = rows.merge(selected[keys], on=keys, validate="many_to_one")
        rows, _, _ = hardware.apply(rows, EVENT)
        first_builds.append(rows)
    selected = pd.concat(first_builds).groupby("equipment")
    # Nuclear is present in the inventory catalogue, with an opening-stock
    # exclusion from the 2025 new-build schedule.
    editions = pd.concat([editions, pd.DataFrame([{
        "equipment": "nuclear", "design_database": "stem-SPS1_bas0-2025-ecoinvent-3.12-cutoff",
        "stem_variable": "Electricity generation capacity additions|Nuclear Fuel|Nuclear power plants",
    }])], ignore_index=True)
    editions = editions.merge(ratings(), on=["equipment", "stem_variable"], validate="one_to_one")
    demands = pd.read_csv(RUN / "end_of_life/construction_demands.csv")
    nuclear = demands.loc[demands.equipment.eq("nuclear") & demands.role.isin({"construction_component", "existing_first_build"})]
    terminals = metal_products()
    details = []
    for row in editions.itertuples(index=False):
        if row.equipment == "nuclear":
            recipe = nuclear.loc[nuclear.database.eq(row.design_database)].rename(
                columns={"database": "inventory_database", "role": "inventory_role", "demand_per_bundle": "amount_per_bundle"}
            )
        else:
            recipe = selected.get_group(row.equipment)
        if recipe.empty or not recipe.inventory_database.eq(row.design_database).all():
            raise ValueError(f"Wrong edition for foreground construction of {row.equipment}")
        # Pack offsets replace exchanges reached through three existing levels.
        roots = [(bd.get_node(database=row.design_database, code=item.code), item.amount_per_bundle,
                  2 if item.inventory_role == "vehicle_pack_hardware_change" else 5)
                 for item in recipe.itertuples(index=False)]
        for node, amount, depth in roots:
            for name, product, location, kg, hops, path in trace(node, amount, terminals, limit=depth):
                details.append((row.equipment, row.design_database, row.unit_basis, row.basis_per_bundle,
                                name, product, location, kg, kg / row.basis_per_bundle, hops, path))
    frame = pd.DataFrame(details, columns=["equipment", "design_database", "unit_basis", "basis_per_bundle",
                                           "indicator", "material_feed", "provider_location", "kg_per_bundle",
                                           "kg_per_unit", "foreground_hops", "path"])
    if frame.empty:
        raise ValueError("The explicit foreground trace returned no material inputs.")
    frame.to_csv(output / "foreground_metal_paths.csv.gz", compression="gzip", index=False)
    frame.groupby(["equipment", "design_database", "unit_basis", "indicator"], as_index=False).kg_per_unit.sum().to_csv(
        output / "foreground_metal_subtotals.csv", index=False)
    print(f"{frame.equipment.nunique()} of {len(editions)} designs with explicit material paths. {len(frame)} quantified paths.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    build(args.output)
