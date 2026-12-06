"""Extract initial construction inputs for the Swiss wood gasification proxy."""

import csv
import json

import bw2data as bd

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "wood_gasification"
SOURCE_ACTIVITY = "synthetic gas factory construction"
SOURCE_PRODUCT = "synthetic gas factory"
SCOPE = (
    "Initial construction inputs for the Swiss reference plant, through syngas "
    "conditioning. The documented equipment covers drying, size reduction, "
    "gasification and syngas treatment. Dedicated methanation and methane "
    "compression equipment are outside the documented construction scope."
)


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    anchor, = [row["database"] for row in catalogue["databases"]
               if row["scenario"] == "SPS1_bas0" and row["year"] == 2025]
    bd.projects.set_current(catalogue["project"], writable=False)
    factory = bd.get_node(database=anchor, name=SOURCE_ACTIVITY, product=SOURCE_PRODUCT, location="CH", unit="unit")
    reference, = factory.production()
    if reference.input.key != factory.key or reference["amount"] != 1:
        raise ValueError("Expected one unit of Swiss synthetic gas factory construction")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location",
                         "target_unit", "decision"))
        for exchange in factory.technosphere():
            provider, amount = exchange.input, exchange["amount"]
            name, unit = provider["name"], provider["unit"]
            if amount <= 0:
                writer.writerow(("Retirement", name, amount, unit, "", "", "", "", "", "Exclude disposal."))
            elif provider["reference product"].startswith("heat,"):
                writer.writerow(("Heat", name, amount, unit, "", "", "", "", "",
                                 "The furnace proxy does not distinguish initial construction from other heat use."))
            else:
                stage = "Construction energy" if unit in {"kilowatt hour", "megajoule"} else "Construction material"
                writer.writerow((stage, name, amount, unit, 1, name, provider["reference product"],
                                 provider["location"], unit, "Retain the original construction amount."))
        for exchange in factory.biosphere():
            flow = exchange.input
            writer.writerow(("Land use", flow["name"], exchange["amount"], flow["unit"], "", "", "", "", "",
                             "Exclude the direct land flow from this construction metals inventory."))

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-wood-gasification", activity="wood gasifier construction, initial build",
        product="wood gasification equipment, initial build", location="CH", code="swiss-5-mw-syngas-factory",
        source="ecoinvent 3.12 cutoff Swiss synthetic gas factory construction", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    dry_wood_min, dry_wood_max = 32_000, 35_000
    methane_yield, methane_lhv = 0.270, 34.4
    dry_wood_midpoint = (dry_wood_min + dry_wood_max) / 2
    mw_per_kg_per_day = methane_yield * methane_lhv / 86_400
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Construction", "The source uses twice the furnace material schedule to account for wood preparation and syngas treatment. It identifies diesel and electricity as construction energy."),
            ("Rated output", "Apply the fluidised-route biomethane yield and lower heating value to the midpoint of the factory's dry-wood throughput. The rate is per operating day, so annual operating days and lifetime are unnecessary for the capacity conversion."),
            ("Operating recipe", "The ecoinvent production process also lists process heat equipment and operating catalyst demand. The construction recipe uses the installed plant schedule and the documented plant throughput."),
        ),
        "Sources": (
            ("Anchor scenario database", anchor),
            ("Source factory activity code", factory.key[1]),
            ("Source fuel production activity", "biomethane production, high pressure from synthetic gas, wood, fluidised technology (CH), ecoinvent 3.12 cutoff"),
            ("ecoinvent Report 17, section 18.4.5 and Table 18.10",
             "https://www.scribd.com/document/1010441100/Jungbluth-2007-17-Bioenergy"),
            ("ecoinvent 3.11 gas factory market documentation",
             "https://ecoquery.ecoinvent.org/3.11/undefined/dataset/113305"),
        ),
        "Quantity checks": (
            ("Reference syngas output, MW", 5),
            ("Minimum dry wood throughput, kg/day", dry_wood_min),
            ("Maximum dry wood throughput, kg/day", dry_wood_max),
            ("Midpoint dry wood throughput, kg/day", dry_wood_midpoint),
            ("Net biomethane yield, Nm³/kg dry wood", methane_yield),
            ("Biomethane lower heating value, MJ/Nm³", methane_lhv),
            ("Midpoint biomethane output, Nm³/day", dry_wood_midpoint * methane_yield),
            ("Minimum biomethane rating, MW LHV", dry_wood_min * mw_per_kg_per_day),
            ("Maximum biomethane rating, MW LHV", dry_wood_max * mw_per_kg_per_day),
            ("Midpoint biomethane rating, MW LHV", dry_wood_midpoint * mw_per_kg_per_day),
            ("Bundles per GW of biomethane capacity", 1000 / (dry_wood_midpoint * mw_per_kg_per_day)),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 53
        sheet.column_dimensions["B"].width = 109
    path = DIRECTORY / "wood_gasification_3_60125_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
