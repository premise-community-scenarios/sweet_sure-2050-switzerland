"""Reconcile gasifier material quantities, treatment supplies and service intervals."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from math import isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_retirement_schedule import reconciled


POPLAR = "poplar_ft_diesel"
GAYA = "gaya_waste_gasification"
HYDROPILOT = "hydropilot"
REFRACTORY = "refractory, high aluminium oxide, packed"
CARBON = "spent activated carbon, granular"
ROAD = "transport, freight, lorry"
RAIL = "transport, freight, train"
CAUSTIC = "sodium hydroxide, without water, in 50% solution state"
WATER = "water, deionised"
CARBONATE = "calcium carbonate, precipitated"
ELECTRICITY = "electricity, medium voltage"


def ledger(equipment):
    with (RUN / equipment / "source_ledger.tsv").open(newline="", encoding="utf-8") as stream:
        return {row["label"]: row for row in DictReader(stream, delimiter="\t")
                if row["unit"] == "kilogram" and row["amount"]}


def purchased(row):
    return float(row["amount"]) * float(row["factor"])


def dry_zinc_treatment_rates():
    """Recalculate De Micco et al. Fig. 3 and Tables 3–4 per kg dry sorbent."""
    zinc_fraction = 0.76 * 65.38 / (65.38 + 15.999) + 0.09 * 65.38 / (65.38 + 32.06)
    cell_power = 4.5 * 2.240 * 0.5 / 1.295  # Wh/g equals kWh/kg of deposited zinc.
    return {CARBONATE: 0.17 / 0.83, ELECTRICITY: cell_power * zinc_fraction * 0.968}


def collection(database, market, waste):
    node = bd.get_node(database=database, name=market, product=waste, location="CH")
    rates = {e.input["reference product"]: (e.input.key[1], e["amount"]) for e in node.technosphere()
             if e.input["reference product"] in (ROAD, RAIL)}
    assert rates.keys() == {ROAD, RAIL}
    return rates


def carbon_burdens(database, quantity, domestic):
    source = bd.get_node(database=database, name="treatment of spent activated carbon, granular from hard coal, reactivation",
                         location="RER", product="activated carbon, granular")
    feed, = [e for e in source.technosphere() if e.input["reference product"] == CARBON]
    scale = quantity / feed["amount"]
    flows = defaultdict(float)
    for exchange in source.technosphere():
        if exchange.input.key != feed.input.key:
            flows["treatment", exchange.input.key[1]] += exchange["amount"] * scale
    for exchange in source.biosphere():
        flows["direct_emission", exchange.input.key[1]] += exchange["amount"] * scale
    for provider, coefficient in domestic.values():
        flows["treatment", provider] += coefficient * quantity
    return {key: amount for key, amount in flows.items() if amount}


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}
    poplar, gaya, pilot = (ledger(e) for e in (POPLAR, GAYA, HYDROPILOT))
    poplar_lining = purchased(poplar["Gasifier refractory lining"])
    gaya_gasifier = purchased(gaya["Gasifier lining"])
    gaya_combustor = purchased(gaya["Char combustor lining"])
    nickel = gaya["Nickel in first catalyst bed"]
    # Reconstruct the nominal dry charge using the oxygen in the NiO fraction.
    gaya_ni = purchased(nickel) * (58.6934 + 15.999) / 58.6934 + purchased(gaya["Alumina support in first catalyst bed"])
    gaya_zinc = purchased(gaya["First zinc-oxide guard charge"])
    gaya_carbon = purchased(gaya["First activated-carbon charge"])
    pilot_ru = purchased(pilot["Carbon support in first catalyst charge"]) + float(pilot["Refined ruthenium in first catalyst charge"]["amount"])
    pilot_zinc = purchased(pilot["Zinc oxide sulfur guard"])
    rows = defaultdict(list)
    carbon_rows = defaultdict(list)
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] not in {POPLAR, GAYA, HYDROPILOT}:
            continue
        if row["source"] == "scrap_processing" and row["material_basis_products"] == CARBON:
            assert row["equipment"] == GAYA
            carbon_rows[row["database"]].append(row)
        else:
            rows[row["equipment"], row["database"], row["material_basis_products"]].append(row)

    compared = Counter()
    for database in databases:
        domestic = collection(database, "market for hazardous waste, for incineration", "hazardous waste, for incineration")
        mineral = collection(database, "market for waste brick", "waste brick")
        waste_freight = {product: rate for product, (_, rate) in domestic.items()}
        mineral_freight = {product: rate for product, (_, rate) in mineral.items()}
        groups = {
            (POPLAR, REFRACTORY): (poplar_lining, (10, 20), 25, {"waste brick": -1, **mineral_freight}),
            (GAYA, "Gasification: Gasifier lining"): (gaya_gasifier, (10,), 20, {"spent high-alumina gasifier lining": -1}),
            (GAYA, "Gasification: Char combustor lining"): (gaya_combustor, (), 0, {"spent high-alumina char combustor lining": -1}),
            (GAYA, "Initial media: Alumina support in first catalyst bed"): (gaya_ni, tuple(range(2, 20, 2)), 20, {
                "spent GAYA nickel-alumina methanation catalyst": -1, CAUSTIC: 5 * 1.06 * 0.040,
                WATER: 5 * 1.043 - 2 * 5 * 1.06 * 0.040, **waste_freight,
            }),
            (GAYA, "Initial media: First zinc-oxide guard charge"): (gaya_zinc, tuple(range(2, 20, 2)), 20, {
                "spent GAYA zinc oxide sorbent, dry charge basis": -1, **waste_freight, **dry_zinc_treatment_rates(),
            }),
            (GAYA, "Initial media: First activated-carbon charge"): (gaya_carbon, (), 0, {CARBON: -1}),
            (HYDROPILOT, "zinc oxide"): (pilot_zinc, (), 0, {
                "spent hydrothermal zinc oxide sorbent, dry charge basis": -1, **waste_freight,
            }),
            (HYDROPILOT, "activated carbon, granular"): (pilot_ru, (), 0, {
                "spent Ru on activated carbon catalyst": -1, **waste_freight,
            }),
            (HYDROPILOT, "stone wool, packed"): (purchased(pilot["Heater and hot pipe insulation"]), (), 0,
                                               {"waste mineral wool, for final disposal": -1}),
            (HYDROPILOT, "cable, unspecified"): (purchased(pilot["Process cabling"]), (), 0, {"waste electric wiring": -1}),
            (HYDROPILOT, "electronics, for control units"): (purchased(pilot["Process controls and instrumentation"]), (), 0,
                                                            {"used industrial electronic device": -1}),
        }
        for (equipment, basis), (mass, ages, final_age, providers) in groups.items():
            group = rows[equipment, database, basis]
            assert len(group) == len(providers) and {row["product"] for row in group} == providers.keys()
            for row in group:
                amount = mass * providers[row["product"]]
                assert int(row["component_lifetime_years"] or 0) == final_age
                assert tuple(map(int, filter(None, row["replacement_lifetime_years"].split(",")))) == ages
                assert isclose(float(row["retirement_demand_per_bundle"]), amount, rel_tol=1e-11)
                assert isclose(float(row["deferred_replacement_treatment_per_bundle"]), amount * len(ages), rel_tol=1e-11)
                compared[equipment] += 1

        observed = defaultdict(float)
        for row in carbon_rows[database]:
            assert not row["replacement_lifetime_years"] and not row["component_lifetime_years"]
            assert float(row["deferred_replacement_treatment_per_bundle"]) == 0
            observed[row["inventory_role"], row["code"]] += float(row["retirement_demand_per_bundle"])
        assert reconciled(observed, carbon_burdens(database, gaya_carbon, domestic))
        compared["GAYA reactivation burdens"] += len(carbon_rows[database])

    report = {"databases_checked": len(databases), "routes_checked": compared,
              "poplar_gasifier_lining_kg_per_bundle": poplar_lining,
              "gaya_lining_kg_per_bundle": {"gasifier": gaya_gasifier, "combustor": gaya_combustor},
              "gaya_media_kg_per_bundle": {"nickel catalyst": gaya_ni, "zinc sorbent": gaya_zinc, "activated carbon": gaya_carbon},
              "gaya_zinc_treatment_per_kg_dry": dry_zinc_treatment_rates(),
              "hydropilot_media_kg_per_bundle": {"ruthenium catalyst": pilot_ru, "zinc sorbent": pilot_zinc}}
    formatted = json.dumps(report, indent=2) + "\n"
    (folder / "gasifier_retirement_validation.json").write_text(formatted)
    print(formatted, end="")


if __name__ == "__main__":
    main()
