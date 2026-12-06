"""Size the initial RWGS and GTL construction inputs for STEM PtL diesel."""

import csv
import json
from math import isclose

import bw2data as bd

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN, WINDOW

DIRECTORY = RUN / "ptl_diesel"
SOURCE = "https://ndownloader.figshare.com/files/3918448"
DIESEL = "diesel production, synthetic, fischer tropsch process, hydrogen from electrolysis, energy allocation"
SYNGAS = "syngas, RWGS, production, for fischer tropsch process, hydrogen from electrolysis"
CO = "carbon monoxide, from RWGS, for fischer tropsch process, hydrogen from electrolysis"
GTL = "gas-to-liquid plant construction"
RWGS = "fixed bed reactor for RWGS"
TANK = "RWGS tank construction"
SCOPE = (
    "Diesel energy share of a GTL plant and its paired RWGS reactors, from supplied hydrogen "
    "and captured carbon dioxide to the plant-gate diesel. Includes the GTL steel and concrete, "
    "RWGS vessel steel and first RWGS catalyst and sorbent charges. The GTL reference has no "
    "quantified FT catalyst charge. The auxiliary syngas tank has no verified useful capacity. "
    "Hydrogen and carbon dioxide supply infrastructure fall outside this construction bundle."
)


def input_exchange(activity, supplier_name, unit):
    exchange, = [exc for exc in activity.technosphere()
                 if exc.input["name"] == supplier_name and exc.input["unit"] == unit]
    return exchange


def route(database):
    """Trace the exact scenario providers used by the European PtL diesel recipe."""
    diesel = bd.get_node(database=database, name=DIESEL, location="EUR", unit="kilogram")
    direct_plant = input_exchange(diesel, GTL, "unit")
    syngas = input_exchange(diesel, SYNGAS, "kilogram")
    carbon_monoxide = input_exchange(syngas.input, CO, "kilogram")
    reactor = input_exchange(carbon_monoxide.input, RWGS, "unit")
    tank = input_exchange(syngas.input, TANK, "unit")
    # These are operating doses in the current database. Build quantities use
    # the source nameplate rates and first equipment fit below.
    expected = (1 / (300 * 30 * 18_000 * 1_000), 2.26, 0.875, 1 / (5_800 * 8_000 * 30), 5.71e-6)
    for exchange, amount in zip((direct_plant, syngas, carbon_monoxide, reactor, tank), expected, strict=True):
        if exchange.input.key[0] != database or not isclose(exchange["amount"], amount, rel_tol=1e-6):
            raise ValueError(f"Unexpected PtL link or dose in {database}: {exchange.input.key}")
    return direct_plant.input, reactor.input, tank.input


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    anchor, = [row["database"] for row in catalogue["databases"]
               if row["scenario"] == "SPS1_bas0" and row["year"] == WINDOW[0]]
    bd.projects.set_current(catalogue["project"], writable=False)
    plant, reactor, tank = route(anchor)

    # Use the output balance in Table S3. Each energy amount is GJ per
    # operating day. S10's 18,000-t/day factor is the rounded version.
    liquid_products = {"Naphtha": 190_189, "Kerosene": 143_100, "Diesel": 286_404, "Base oil": 164_908}
    total_liquids = sum(liquid_products.values())
    diesel_share = liquid_products["Diesel"] / total_liquids
    diesel_mw = liquid_products["Diesel"] / 86.4
    syngas_kg_day = 40_967_000
    co_kg_h = syngas_kg_day * 0.875 / 24
    rwgs_pairs = co_kg_h / 5_800
    components = (
        (plant, "GTL construction", diesel_share, {
            "market for concrete, 30MPa": (345_000, 345_000),
            "market for steel, low-alloyed": (7_200_000, 7_200_000),
            "market for reinforcing steel": (7_200_000, 7_200_000),
        }),
        (reactor, "RWGS construction", diesel_share * rwgs_pairs, {
            "market for steel, low-alloyed": (4_760, 4_760),
            "market for steel, chromium steel 18/8, hot rolled": (4_760, 4_760),
            "market for zeolite, powder": (26_700, 2 * 1_780),
            "RWGS catalyst": (6_600, 2 * 440),
        }),
    )
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        for activity, stage, allocation, retained in components:
            production, = activity.production()
            if production.input.key != activity.key or production["amount"] != 1:
                raise ValueError(f"Expected one construction reference unit for {activity.key}")
            amounts_seen = {}
            for exchange in activity.technosphere():
                provider, amount = exchange.input, exchange["amount"]
                name, unit = provider["name"], provider["unit"]
                if amount <= 0:
                    writer.writerow(("Retirement", name, amount, unit, "", "", "", "", "", "Exclude retirement from the initial build."))
                    continue
                original, initial = retained[name]
                if name in amounts_seen or not isclose(amount, original, rel_tol=1e-6):
                    raise ValueError(f"Unexpected material quantity for {activity.key}: {name}, {amount}")
                amounts_seen[name] = amount
                note = ("Use the installed quantity from the source inventory." if original == initial else
                        f"The source's {original:g} kg covers lifetime charges. Retain {initial:g} kg in the two first charges.")
                writer.writerow((stage, name, amount, unit, allocation * initial / original, name,
                                 provider["reference product"], provider["location"], unit, note))
            if amounts_seen.keys() != retained.keys():
                raise ValueError(f"Missing verified construction inputs for {activity.key}")
            for exchange in activity.biosphere():
                flow = exchange.input
                writer.writerow(("Occupation", flow["name"], exchange["amount"], flow["unit"], "", "", "", "", "",
                                 "Exclude direct site occupation from construction metal demands."))
        for exchange in tank.technosphere():
            provider = exchange.input
            writer.writerow(("Unrated auxiliary", f"{tank['name']} — {provider['name']}", exchange["amount"], provider["unit"],
                             "", "", "", "", "", "CLIC declares no useful capacity or lifetime for this tank. Record the physical input without converting the operating dose into a new build."))

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-ptl-diesel", activity="power-to-liquid plant construction, diesel share",
        product="power-to-liquid plant, diesel share", location="CH", code="giesen-ptl-diesel-energy-share",
        source=f"Van der Giesen et al. (2014), SI S7–S10 and Tables S3, S17–S22. {SOURCE}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Rated diesel output", "Use Table S3 gasoil energy output of 286,404 GJ per operating day and a total of 784,601 GJ/day across naphtha, kerosene, diesel and base oil. Lines for internal process heat do not represent an exported product."),
            ("GTL capacity", "Table S3 rates the Pearl-based proxy at about 18,171 tonnes/day of product. S10 rounds this to 18,000 tonnes/day and uses 300 operating days and a 30-year life for the legacy per-kg coefficient. The build scales on operating-day nameplate output."),
            ("Paired RWGS capacity", "The study assumes 2,900 kg CO in a 30-minute productive cycle, with two alternating vessels. Use 5,800 kg CO/hour for one paired unit. Size the pairs at 87.5% CO in the 40,967 tonnes/day syngas stream."),
            ("Construction allocation", "Allocate both the FT plant and RWGS pairs by diesel's 36.503% share of liquid-fuel and base-oil energy. Allocate each common asset once. The original 37% used in the production inventory rounds this same product split."),
            ("First charges", "Keep the steel for both RWGS vessels and the first 2 × 440 kg catalyst and 2 × 1,780 kg zeolite charges from S7. The catalyst continues to use each scenario's existing RWGS catalyst suppliers."),
            ("Additional tank", "The linked 300 kg steel tank is listed at 5.71e-6 unit/kg syngas. The CLIC record gives no tank volume, rate, or lifetime. The source's syngas-blending inventory in Table S20 gives no separate tank. Its materials are recorded in the ledger without scoring a capacity-scaled count."),
            ("Reference limitations", "The GTL materials are a Pearl-based screening proxy. The RWGS rate extrapolates a lab result to a hypothetical unit. The original GTL construction inventory identifies FT catalyst type without a first-charge amount. No cancellation of existing production inventory exchanges is implied."),
        ),
        "Sources": (
            ("Original supporting information, Table S3", SOURCE + "#page=9"),
            ("RWGS first charges and rate, S7–S8", SOURCE + "#page=7"),
            ("Source GTL equipment basis, S10 and Table S21", SOURCE + "#page=10"),
            ("CLIC paired RWGS reactor", "https://clic.psi.ch/datasets/fixed-bed-reactor-for-rwgs/versions/1.0.1/"),
            ("CLIC GTL plant", "https://clic.psi.ch/datasets/gas-to-liquid-plant-construction/versions/1.0.1/"),
            ("CLIC syngas blending and additional tank documentation", "https://clic.psi.ch/datasets/syngas-rwgs-production-for-fischer-tropsch-process-hydrogen-from-electrolysis/versions/1.0.1/"),
            ("Anchor scenario database", anchor),
            ("Source GTL activity code", plant.key[1]),
            ("Source RWGS activity code", reactor.key[1]),
            ("Unrated auxiliary tank activity code", tank.key[1]),
        ),
        "Quantity checks": (
            *((f"{name} design output, MW LHV", energy / 86.4) for name, energy in liquid_products.items()),
            ("Combined liquid design output, MW LHV", total_liquids / 86.4),
            ("Diesel share of liquid energy", diesel_share),
            ("Syngas to GTL, kg per operating day", syngas_kg_day),
            ("CO for the reference plant, kg/hour", co_kg_h),
            ("One RWGS pair, kg CO/hour", 5_800),
            ("RWGS pair equivalents across all products", rwgs_pairs),
            ("RWGS pair equivalents allocated to diesel", rwgs_pairs * diesel_share),
            ("Plant equivalents per GW diesel output", 1_000 / diesel_mw),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 56
        sheet.column_dimensions["B"].width = 112
    path = DIRECTORY / "ptl_diesel_3314_86_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
