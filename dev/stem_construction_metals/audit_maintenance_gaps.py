"""Audit candidate maintenance suppliers, existing oil inputs and STEM dispatch."""

from collections import defaultdict
from math import fsum, isclose
import json

import bw2data as bd

from build_maintenance_register import read
from map_construction import RUN, WINDOW, dataset_index, resolve_activity, write_csv


STORAGE = {
    "Battery storage large size centralised": 4,
    "Battery storage medium size centralised": 4,
    "Batteries in industry": 4,
    "Batteries in residential single family houses": 2.5,
    "Batteries in residential multi-family houses": 2.5,
    "Batteries in Services sector": 4,
}
TURBINES = ("Gas turbines combined cycle", "Gas turbines open cycle", "Gas turbines combined cycle CCS")
SUPPLIERS = (
    ("wind lubricant proxy", "market for lubricating oil", "RER", "lubricating oil"),
    ("existing Swiss spent-oil route", "market for waste mineral oil", "CH", "waste mineral oil"),
    ("oil treatment candidate to audit separately", "treatment of waste mineral oil, hazardous waste incineration", "CH", "waste mineral oil"),
    ("gearbox iron", "market for cast iron", "GLO", "cast iron"),
    ("gearbox steel", "market for steel, low-alloyed, hot rolled", "GLO", "steel, low-alloyed, hot rolled"),
    ("generator copper", "market for copper, cathode", "GLO", "copper, cathode"),
    ("gearbox fabrication proxy", "market for metal working, average for steel product manufacturing", "GLO", "metal working, average for steel product manufacturing"),
    ("approved LFP pack proxy", "market for battery, Li-ion, LFP, rechargeable", "GLO", "battery, Li-ion, LFP, rechargeable"),
    ("pack-only stationary alternative", "battery pack production, lithium-ion, lfp, without electronics", "GLO", "battery pack, Li-ion, LFP, without electronics"),
    ("stationary storage wrapper with treatment and electronics", "market for battery capacity, Li-ion, LFP, stationary", "GLO", "electricity storage capacity"),
    ("refractory material proxy", "market for refractory, high aluminium oxide, packed", "GLO", "refractory, high aluminium oxide, packed"),
    ("refractory material proxy", "market for silicon carbide", "GLO", "silicon carbide"),
    ("hot-section alloy screening proxy", "market for iron-nickel-chromium alloy", "GLO", "iron-nickel-chromium alloy"),
    ("electric boiler air filter proxy", "air filter production, decentralized unit, 180-250 m3/h", "RER", "air filter, decentralized unit, 180-250 m3/h"),
    ("expansion vessel size analogue", "expansion vessel production, 25l", "CH", "expansion vessel, 25l"),
    ("V80 gearbox high-alloy steel proxy", "market for steel, chromium steel 18/8, hot rolled", "GLO", "steel, chromium steel 18/8, hot rolled"),
    ("cabinet filter material", "market for textile, nonwoven polypropylene", "GLO", "textile, nonwoven polypropylene"),
    ("cabinet filter treatment", "treatment of waste plastic, mixture, municipal incineration FAE", "CH", "waste plastic, mixture"),
)
WIND = ("electricity production, wind, 1-3MW turbine, onshore", "CH", "electricity, high voltage")
ORC = (
    ("wood_chp_industry", 2000, 200),
    ("wood_chp_district", 6667, 1000),
)
ORC_PRODUCTS = ("electricity, high voltage", "heat, district or industrial, other than natural gas")
INDUSTRIAL_HEAT_PUMP_BUILD = ("heat pump production, industrial, water-water, 100 kW", "RER", "heat pump, water-water, 100kW")
RETAINED_OPERATION_SERVICE = (
    (("wood_gasification_initial",), ("synthetic gas production, from wood, at fluidized bed gasifier", "CH", "synthetic gas"),
     ("zeolite, powder", "waste zeolite"), "Matched replacement purchase and waste in the syngas step. Keep the per-output amounts with operation."),
    (("oil_chp_district", "oil_chp_industry"), ("heat and power co-generation, oil", "CH", "electricity, high voltage"),
     ("waste mineral oil",), "Existing spent oil per allocated electricity. No matched fresh maintenance oil amount is identifiable."),
    (("oil_chp_district", "oil_chp_industry"), ("heat and power co-generation, oil", "CH", "heat, district or industrial, other than natural gas"),
     ("waste mineral oil",), "Existing spent oil per allocated heat. No matched fresh maintenance oil amount is identifiable."),
    (("oil_peak",), ("electricity production, oil", "CH", "electricity, high voltage"),
     ("waste mineral oil",), "Existing spent oil per kWh. No matched fresh maintenance oil amount is identifiable."),
)
CCGT_NAME = "gas power plant construction, combined cycle, 400MW electrical"
CCGT_PLANTS = tuple((CCGT_NAME, region, "gas power plant, combined cycle, 400MW electrical")
                    for region in ("RER", "RoW"))
CCGT_PARTS = {"nickel, class 1", "chromium", "cobalt", "ceramic tile"}
HEATING = (
    ("heat production, borehole heat exchanger, brine-water heat pump 10kW", "CH", "heat, brine-water heat pump 10kW"),
    ("heat production, at heat pump 30kW, allocation exergy", "CH", "heat, central or small-scale, other than natural gas"),
    ("heat production, water-water heat pump, industrial, 100kW", "EUR", "heat, water-water heat pump, industrial, 100kW"),
)


def direct_terms(activity, product):
    return fsum(ex["amount"] for ex in activity.technosphere() if ex.input["reference product"] == product)


def inspect_orc_oil(editions):
    selectors = [(asset, power, (f"heat and power co-generation, wood chips, {fuel} kW, state-of-the-art 2014", "CH", product))
                 for asset, fuel, power in ORC for product in ORC_PRODUCTS]
    for database in editions:
        index = dataset_index(database, {selector[0] for _, _, selector in selectors})
        totals = {}
        for equipment, power, selector in selectors:
            _, unit, code = resolve_activity(index, selector)
            activity = bd.get_node(database=database, code=code)
            oil = direct_terms(activity, "lubricating oil")
            waste = direct_terms(activity, "waste mineral oil")
            plant = direct_terms(activity, f"heat and power co-generation unit, organic Rankine cycle, {power}kW electrical")
            if plant <= 0 or oil <= 0 or oil != -waste or unit not in ("kilowatt hour", "megajoule"):
                raise ValueError(f"Unexpected ORC lubricant accounting in {activity.key}")
            lifetime = oil / plant
            if not isclose(totals.setdefault(equipment, lifetime), lifetime, rel_tol=1e-6):
                raise ValueError(f"Heat and electricity oil totals disagree in {database}/{equipment}")
            yield {"equipment": equipment, "database": database, "operation": selector[0], "product": selector[2],
                   "operation_code": code, "operation_unit": unit, "oil_kg_per_output": oil,
                   "waste_oil_signed_kg_per_output": waste, "source_kg_oil_per_plant": lifetime}


def inspect_industrial_heat_pump(editions):
    operation = HEATING[-1]
    for database in editions:
        index = dataset_index(database, {operation[0], INDUSTRIAL_HEAT_PUMP_BUILD[0]})
        _, unit, operation_code = resolve_activity(index, operation)
        _, _, build_code = resolve_activity(index, INDUSTRIAL_HEAT_PUMP_BUILD)
        heat = bd.get_node(database=database, code=operation_code)
        build = bd.get_node(database=database, code=build_code)
        purchased, = [e for e in heat.technosphere() if e.input["reference product"] == "tetrafluoroethane, R134a"]
        released, = [e for e in heat.biosphere() if e.input["name"] == "1,1,1,2-Tetrafluoroethane"]
        lubricant, = [e for e in build.technosphere() if e.input["reference product"] == "lubricating oil"]
        lifetime_mj = 43_200_000
        if (unit != "megajoule" or not isclose(purchased["amount"] * lifetime_mj, 74.75, abs_tol=0.02)
                or not isclose(released["amount"] * lifetime_mj, 0.65, abs_tol=0.003)
                or not isclose(lubricant["amount"], 40, rel_tol=1e-6)):
            raise ValueError(f"Review CLIC consumables and operating output in {heat.key}")
        for role, exchange in (("refrigerant_purchase", purchased), ("direct_emission", released), ("lubricant_purchase", lubricant)):
            node = exchange.input
            bio = role == "direct_emission"
            yield {"equipment": "pump_industry", "database": database, "operation_name": heat["name"],
                   "operation_product": heat["reference product"], "operation_location": heat["location"],
                   "operation_unit": unit, "operation_code": operation_code, "role": role, "name": node["name"],
                   "product": node.get("reference product", ""), "location": node.get("location", ""),
                   "unit": node["unit"], "code": node.key[1], "biosphere_database": node.key[0] if bio else "",
                   "compartment": "::".join(node["categories"]) if bio else "", "amount": exchange["amount"]}


def retained_operation_maintenance(editions):
    for database in editions:
        index = dataset_index(database, {selector[0] for _, selector, _, _ in RETAINED_OPERATION_SERVICE})
        for assets, selector, products, basis in RETAINED_OPERATION_SERVICE:
            _, unit, code = resolve_activity(index, selector)
            node = bd.get_node(database=database, code=code)
            flows = [e for e in node.technosphere() if e.input["reference product"] in products]
            if {e.input["reference product"] for e in flows} != set(products) or not all(e["amount"] for e in flows):
                raise ValueError(f"Unresolved retained maintenance link in {node.key}")
            if len(products) == 2 and not isclose(fsum(e["amount"] for e in flows), 0, abs_tol=1e-12):
                raise ValueError(f"The syngas zeolite inputs and outputs no longer match in {node.key}")
            for equipment in assets:
                for exchange in flows:
                    supplier = exchange.input
                    yield {"equipment": equipment, "database": database, "operation": selector[0],
                           "operation_product": selector[2], "operation_unit": unit, "operation_code": code,
                           "name": supplier["name"], "product": supplier["reference product"], "location": supplier["location"],
                           "unit": supplier["unit"], "code": supplier.key[1], "amount_per_operation_unit": exchange["amount"],
                           "basis": basis}


def inspect_brightway(editions):
    inventory, embedded, ccgt_parts = [], [], []
    selectors = [WIND, *HEATING, *CCGT_PLANTS, *((name, loc, product) for _, name, loc, product in SUPPLIERS)]
    for database in editions:
        index = dataset_index(database, {item[0] for item in selectors})
        verified = {}
        for selector in selectors:
            match = resolve_activity(index, selector)
            if match is None:
                raise ValueError(f"Unavailable exact match in {database}: {selector}")
            verified[selector] = match
        for role, name, location, product in SUPPLIERS:
            _, unit, code = verified[name, location, product]
            inventory.append({"database": database, "candidate_role": role, "activity": name,
                              "location": location, "reference_product": product, "unit": unit, "code": code,
                              "operation_location": "", "operation_unit": "", "existing_amount_per_operation_unit": ""})
        _, unit, code = verified[WIND]
        wind = bd.get_node(database=database, code=code)
        build = direct_terms(wind, "wind turbine, 2MW, onshore")
        oil = direct_terms(wind, "lubricating oil")
        waste_oil = direct_terms(wind, "waste mineral oil")
        if unit != "kilowatt hour" or build <= 0 or oil <= 0 or waste_oil != -oil:
            raise ValueError(f"Unexpected Swiss wind lubricant accounting in {wind.key}")
        embedded.append({"database": database, "operation": wind["name"], "operation_code": code,
                         "operation_unit": unit, "oil_kg_per_kwh": oil, "oil_waste_signed_kg_per_kwh": waste_oil,
                         "turbines_per_kwh": build, "source_kg_oil_per_turbine": oil / build})
        for plant in CCGT_PLANTS:
            _, unit, code = verified[plant]
            consumer = bd.get_node(database=database, code=code)
            for exchange in consumer.technosphere():
                supplier = exchange.input
                if supplier["reference product"] not in CCGT_PARTS:
                    continue
                ccgt_parts.append({"database": database, "plant": consumer["name"], "plant_location": plant[1],
                                   "plant_code": code, "plant_unit": unit, "purchased_activity": supplier["name"],
                                   "purchased_product": supplier["reference product"], "purchased_location": supplier["location"],
                                   "purchased_unit": supplier["unit"], "quantity_per_plant": exchange["amount"],
                                   "purchased_code": supplier.key[1]})
        for heater in HEATING:
            _, unit, code = verified[heater]
            heat = bd.get_node(database=database, code=code)
            for ex in heat.exchanges():
                inp = ex.input
                if ex["type"] not in ("technosphere", "biosphere") or not any(
                    token in inp["name"].lower() for token in ("oil", "tetrafluoroethane", "refrigerant")
                ):
                    continue
                inventory.append({"database": database, "candidate_role": f"Existing {ex['type']} in {heat['name']}",
                                  "activity": inp["name"], "location": inp.get("location", ""),
                                  "reference_product": inp.get("reference product", ""), "unit": inp["unit"],
                                  "code": inp.key[1], "operation_location": heater[1], "operation_unit": unit,
                                  "existing_amount_per_operation_unit": ex["amount"]})
    return inventory, embedded, ccgt_parts


def inspect_stem():
    prefix = "Electricity generation"
    indexed = defaultdict(dict)
    for row in read(RUN / "december_input/stem_sps_baselines_full.csv"):
        indexed[row["scenario"]][row["variables"]] = row
    rows = []
    for scenario, variables in sorted(indexed.items()):
        for label in (*STORAGE, *TURBINES):
            suffix = f"|Electricity storage (non hydro)|{label}" if label in STORAGE else f"|Gas|{label}"
            generation = variables[f"{prefix}{suffix}"]
            capacity = variables[f"{prefix} capacity{suffix}"]
            if generation["unit"] != "PJ/yr." or capacity["unit"] != "GWe/yr.":
                raise ValueError(f"Unexpected STEM units for {scenario}/{label}")
            for year in sorted(key for key in generation if key.isdigit() and WINDOW[0] <= int(key) <= WINDOW[1]):
                output_pj = float(generation[year])
                capacity_gw = float(capacity[year])
                # Ignore solver noise at effectively absent capacities. The two quantities are retained for audit.
                hours = output_pj * (1_000_000 / 3_600) / capacity_gw if capacity_gw >= 0.001 else None
                duration = STORAGE.get(label)
                rows.append({"scenario": scenario, "technology": label, "year": year, "generation_pj": output_pj,
                             "capacity_gwe": capacity_gw, "duration_hours_assumed": duration or "",
                             "equivalent_full_load_hours": hours if hours is not None else "",
                             "nominal_equivalent_full_cycles": hours / duration if hours is not None and duration else ""})
    return rows


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    editions = [row["database"] for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]]
    inventory, oil, ccgt_parts = inspect_brightway(editions)
    duty = inspect_stem()
    output = RUN / "maintenance" / "gap_research"
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("verified_providers", inventory), ("wind_existing_lubrication", oil),
                       ("ccgt_embedded_parts", ccgt_parts), ("stem_duty", duty),
                       ("orc_existing_lubrication", list(inspect_orc_oil(editions))),
                       ("industrial_heat_pump_consumables", list(inspect_industrial_heat_pump(editions))),
                       ("retained_operation_maintenance", list(retained_operation_maintenance(editions)))):
        write_csv(output / f"{name}.csv", rows)
    print(f"Verified inventory references in {len(editions)} databases and {len(duty)} STEM duty records.")


if __name__ == "__main__":
    main()
